"""State and ordering tests for graduate.py."""

from datetime import datetime, timezone
import json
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


def dump(*routes):
    return [dict(zip(('method', 'path'), r.split(' ', 1))) for r in routes]


def route_rows(routes, weight=100, obs=None, deleted=(), repo=graduate.REPO):
    """States of `routes` in Go, at `weight`, with /busy left on Python as competing work."""
    snapshot = wave_plan.convert(live())
    if weight:
        canary._matcher(snapshot)['routeRules'].append(urlmap.managed_rule(
            [tuple(r.split(' ', 1)) for r in routes], 1, 'example', weight, canary.INCUMBENT, canary.TARGET))
    python = dump('POST /busy', *(r for r in routes if r not in deleted))
    return {r['route']: r for r in graduate.states(snapshot, dump(*routes), python, {'routes': obs or {}}, NOW, repo)}


QUALIFIED = dict(qualifiedAt='2026-12-27T00:00:00Z', pythonRequests=0, goRequests=500)
DUAL = {
    'GET /v1/flags': 'omi_flags.router',
    'GET /v2/agent/status': 'desktop_agent_vm.router',
    'POST /v2/agent/provision': 'desktop_agent_vm.router',
    'POST /v2/agent/vm/stop-self': 'desktop_agent_vm.router',
    'GET /.well-known/apple-developer-domain-association.txt': 'desktop_core.router',
    'GET /v1/jit/trigger-snapshot': 'retired_app_client_contracts.router',
    'POST /v1/jit/trigger-feedback': 'retired_app_client_contracts.router',
}


@pytest.mark.parametrize('route,router', DUAL.items())
def test_dual_mounted_routes_are_never_picked_for_plain_deletion(route, router):
    row = route_rows([route], obs={route: QUALIFIED})[route]
    assert row['desktopMount'] == router
    action = graduate.next_action([row])
    assert f'move the handler from {router} to a desktop_only router' in action and 'Keep the module' in action
    assert 'review graduation' not in action
    green = route_rows([route], 0, {route: {'oracleGreen': True}})[route]
    if green['golden']:
        assert 'desktop_only unmount PR' in graduate.next_action([green])
        assert 'deletion' not in graduate.next_action([green])
    # Only a measured zero on desktop-backend clears the mount. Unknown does not.
    clear = route_rows([route], obs={route: {**QUALIFIED, 'desktopRequests': 0}})[route]
    assert graduate.next_action([clear]).endswith('review graduation')
    for other in (None, False, 1):
        assert route_rows([route], obs={route: {**QUALIFIED, 'desktopRequests': other}})[route]['desktopMount']


def test_desktop_stub_of_the_same_path_is_not_a_shared_mount():
    # desktop_deprecated answers 410 for these paths from its own module.
    shared = graduate.checkout().shared
    assert 'GET /v3/memories' not in shared and 'GET /v1/conversations' not in shared
    # Mounted on desktop-backend alone.
    assert 'GET /v1/jit/rollout-decision' not in shared


def fake_repo(tmp_path, desktop='app.include_router(one.router)', router='@router.get("/one")\ndef f(): pass',
              probe='/live', image='gcr.io/x/backend'):
    for d in ('routers', 'charts/listen'):
        (tmp_path / 'backend' / d).mkdir(parents=True, exist_ok=True)
    backend = tmp_path / 'backend'
    (backend / 'desktop_backend.py').write_text(f'from routers import one\nimport never_installed\n{desktop}\n')
    (backend / 'app_roles.py').write_text('from routers import one\nMounts = (Mount(one),)\n')
    (backend / 'routers/one.py').write_text(f'import never_installed\nrouter = APIRouter(prefix="/p")\n{router}\n')
    (backend / 'charts/listen/prod_x_values.yaml').write_text(
        f'image: {{repository: {image}}}\nlivenessProbe:\n  httpGet: {{path: {probe}, port: 1}}\n')
    graduate.checkout.cache_clear()
    return tmp_path


def test_checkout_facts_come_from_source(tmp_path):
    facts = graduate.checkout(fake_repo(tmp_path))
    assert facts.shared == {'GET /p/one': 'one.router'}
    assert facts.probes == {'/live': 'listen/prod_x_values.yaml'}
    assert facts.declared == {'GET /p/one': 'backend/routers/one.py'}
    # Another image probes its own server.
    assert graduate.checkout(fake_repo(tmp_path, image='gcr.io/x/pusher')).probes == {}


@pytest.mark.parametrize('broken', [
    dict(desktop='for m in MODULES:\n    app.include_router(m.router)'),
    dict(desktop='app.include_router(*routers)'),
    dict(desktop='app.mount("/x", other)\napp.include_router(one.router)'),
    dict(desktop='pass'),
    dict(router='@router.get(PATHS["x"])\ndef f(): pass'),
    dict(router='router.include_router(elsewhere)'),
    dict(router='@router.get()\ndef f(): pass'),
])
def test_unreadable_desktop_mounts_fail_closed(tmp_path, broken):
    with pytest.raises(ValueError, match='cannot read|no router mounts'):
        graduate.checkout(fake_repo(tmp_path, **broken))


def test_probed_routes_are_held_until_the_probe_moves(tmp_path):
    routes = ['GET /v1/health', 'HEAD /v1/health']
    obs = {r: QUALIFIED for r in routes}
    data = route_rows(routes, obs=obs)
    for route in routes:
        assert 'prod_omi_backend_listen_values.yaml' in data[route]['held']
    assert graduate.next_action(data.values()) == 'POST /busy [python_only] port to Go'
    assert graduate.next_action([data[r] for r in routes]) == 'No actionable routes (2 held, see list)'
    # A migrated probe releases the routes. POST is never probed.
    moved = route_rows(routes, obs=obs, repo=fake_repo(tmp_path, probe='/v1/ready'))
    assert all(moved[r]['held'] is None for r in routes)
    # Deleting the handler while the probe remains is an outage, not a finished route.
    gone = route_rows(routes, deleted=routes, obs={r: {'cleanupVerified': True} for r in routes})
    assert not gone['GET /v1/health']['done'] and 'move the Kubernetes probe' in graduate.next_action(
        [gone['GET /v1/health']])


@pytest.mark.parametrize('weight', [0, 10, 100])
@pytest.mark.parametrize('route', [
    'GET /v2/sync-local-files/{job_id}', 'POST /v2/sync-local-files', 'PUT /v2/sync-local-files',
    'GET /v2/chat-sessions', 'GET /v1/goals/{goal_id}/detail', 'GET /v1/goals/{goal_id}/history'])
def test_excluded_routes_never_stall_the_loop(route, weight):
    # The excluded route outranks /busy on volume in every state.
    if weight and '{' in route:
        row = {**route_rows([route], 0)[route], 'state': 'go_10' if weight == 10 else 'go_100', 'requests': 10**9}
        data = {route: row, **{k: v for k, v in route_rows([route], 0).items() if k != route}}
    else:
        data = route_rows([route], weight, {route: {'goRequests': 10**9}})
    assert data[route]['held']
    assert graduate.next_action(data.values()) == 'POST /busy [python_only] port to Go'


def test_finished_slice_is_held_and_a_ramping_slice_is_not():
    for weight, held in ((100, True), (10, False)):
        snapshot = wave_plan.convert(live())
        canary._matcher(snapshot)['routeRules'].append(urlmap.managed_rule(
            wave_plan.routes(wave_plan.wave('P1')), 1, 'poll', weight, canary.INCUMBENT, canary.TARGET))
        routes = dump('GET /v1/conversations')
        row = next(graduate.states(snapshot, routes, routes, {}, NOW))
        assert row['state'] == 'go_10' and bool(row['held']) is held


def test_evidence_can_exclude_a_route():
    data = route_rows([ROUTE], obs={ROUTE: {**QUALIFIED, 'exclude': 'K-015'}})
    assert data[ROUTE]['held'] == 'K-015'
    assert graduate.next_action(data.values()).startswith('POST /busy')


def test_policy_tiers_and_exclusions(tmp_path):
    assert rows()[ROUTE]['tier'] == 2
    assert graduate.next_action([rows(10)[ROUTE]]).endswith('(Tier 2)')
    untiered = {k: v for k, v in rows(10)[ROUTE].items() if k != 'tier'}
    assert graduate.next_action([untiered]).endswith('(Tier 2)')
    control = 'GET /v1/candidates/control'
    assert route_rows([control])[control]['tier'] == 1
    policy = graduate.policy()
    assert policy.unmapped == ['K-015', 'K-072']
    # A typo would hold nothing. Every listed route must be one apid declares.
    lines = (graduate.ROOT / 'cmd/apid/testdata/routes.jsonl').read_text().splitlines()
    declared = {graduate.key(f"{r['method']} {r['path']}") for r in map(json.loads, lines)}
    assert policy.excluded.keys() | policy.tiers.keys() <= declared
    for bad in ({'tiers': {'GET /x': 3}, 'exclusions': []}, {'tiers': {'GET /x': True}, 'exclusions': []},
                {'tiers': {}, 'exclusions': [{'id': 'K', 'kind': 'typo', 'reason': 'r', 'routes': []}]}):
        (tmp_path / 'policy.json').write_text(json.dumps(bad))
        with pytest.raises(ValueError):
            graduate.policy(tmp_path / 'policy.json')


def test_every_graduated_route_verifies_from_the_dump_alone():
    routes = sorted(f"{r['method']} {r['pattern']}" for w in wave_plan.WAVES.values()
                    for r in w['routes'] if r.get('graduated') and '{' not in r['pattern'])
    assert 'GET /v1/candidates/control' in routes
    data = route_rows(routes, deleted=routes)
    assert [r for r in routes if not data[r]['done']] == []
    assert graduate.next_action(data.values()) == 'POST /busy [python_only] port to Go'
    # The graduated mark also closes a running 24-hour clock.
    control = 'GET /v1/candidates/control'
    row = route_rows([control], obs={control: QUALIFIED}, deleted=[control])[control]
    assert row['done'] and not row['overdue']
    row = route_rows([control], obs={control: {'cleanupVerified': False}}, deleted=[control])[control]
    assert not row['done']


def test_dump_that_lost_a_declared_handler_is_not_proof_of_deletion():
    # For example a dump taken with OMI_ROLE=sync.
    row = rows(100, deleted=True)[ROUTE]
    assert row['state'] == 'python_deleted' and not row['done']
    assert 'backend/routers/memories.py still declares the handler' in graduate.next_action([row])


def test_zero_traffic_go_100_goes_to_parity_replay():
    clock = {'qualifiedAt': '2026-12-27T00:00:00Z', 'pythonRequests': 0}
    # A qualifiedAt clock, an explicit null, and no clock at all.
    for obs in ({**clock, 'goRequests': 0}, clock, {'goRequests': 0}, {'goRequests': 0, 'qualifiedAt': None}):
        row = rows(100, obs)[ROUTE]
        assert row['parityReplayRequired'] and not row['qualified'] and not row['overdue'] and not row['pending']
        assert 'parity_replay_required' in graduate.next_action([row])
    replayed = rows(100, {**clock, 'goRequests': 0, 'parityReplayGreen': True})[ROUTE]
    assert replayed['qualified'] and replayed['overdue'] and not replayed['parityReplayRequired']
    assert graduate.next_action([replayed]).endswith('review graduation')
    # Unknown traffic is not zero traffic.
    assert 'verify graduation gates' in graduate.next_action([rows(100)[ROUTE]])
    # A deleted handler has nothing left to replay against.
    control = 'GET /v1/candidates/control'
    assert route_rows([control], obs={control: {**clock, 'goRequests': 0}}, deleted=[control])[control]['done']


def test_loop_terminates_over_the_real_inventory():
    """Finish whatever `next` picks. It must drain every actionable route and never pick a trap."""
    lines = (graduate.ROOT / 'cmd/apid/testdata/routes.jsonl').read_text().splitlines()
    go = [{'method': r['method'], 'path': r['path']} for r in map(json.loads, lines)]
    marked = graduate.graduated()
    python = [r for r in go if graduate.key(f"{r['method']} {r['path']}") not in marked]
    data = list(graduate.states(wave_plan.convert(live()), go, python, {}, NOW))
    for row in data:
        if row['state'] != 'python_deleted':
            row.update(state='go_100', qualified=True)
    held = {r['route'] for r in data if r['held'] and not r['done']}
    by_route = {r['route']: r for r in data}
    for _ in range(len(data) + 1):
        picked = graduate.next_action(data)
        if picked.startswith('No '):
            break
        row = by_route[picked.split(' [', 1)[0]]
        assert row['route'] not in held
        assert not (row['desktopMount'] and 'review graduation' in picked)
        row['done'] = True
    assert picked == f'No actionable routes ({len(held)} held, see list)'
    assert {'GET /v1/health', 'HEAD /v1/health', 'POST /v2/sync-local-files'} <= held


def test_cli_names_kills_without_routes(tmp_path, monkeypatch, capsys):
    files = {'map': wave_plan.convert(live()), 'apid': dump(ROUTE), 'python': dump(ROUTE, 'POST /busy')}
    argv = ['graduate.py', 'next']
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content))
        argv += ['--' + name, str(tmp_path / name)]
    monkeypatch.setattr(sys, 'argv', argv)
    graduate.main()
    out, err = capsys.readouterr()
    assert out.startswith('POST /busy') or out.startswith(ROUTE)
    assert 'K-015' in err and 'K-072' in err and 'K-087' not in err


def test_status_poll_wave_at_100_does_not_stall_the_loop():
    route = 'GET /v2/sync-local-files/{job_id}'
    snapshot = wave_plan.convert(live())
    canary._matcher(snapshot)['routeRules'].append(urlmap.managed_rule(
        wave_plan.routes(wave_plan.wave('status-poll')), 1, 'poll', 100, canary.INCUMBENT, canary.TARGET))
    evidence = {'routes': {route: {'goRequests': 10**9}}}
    data = {r['route']: r for r in graduate.states(snapshot, dump(route), dump(route, 'POST /busy'), evidence, NOW)}
    assert data[route]['state'] == 'go_10' and data[route]['weight'] == 100
    assert data[route]['held'].startswith('partial_slice')
    assert graduate.next_action(data.values()) == 'POST /busy [python_only] port to Go'
