"""The Listen URL-map planners on the route-rule form of api.omi.me (SCA-9172).

Fixtures are cut from the live map (`before.json`, path rules, read 2026-12-14) and its
conversion (`converted.json`, one route rule per former path, 13 URL-map tests): the
api.omi.me matcher, one unrelated matcher, the host rules and the tests.
"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.listen_canary_routes import BACKEND_ROOT, HOST, INCUMBENT, RULE_PATHS, SECOND_SLOT, SHARES, plan
from scripts.listend_routes import advance, install, inverse
from scripts.neg_coverage_exporter import routed_backend

FIXTURES = Path(__file__).parent / 'fixtures/urlmap_route_rules'
RELAY = {
    'canaryPercent': 1,
    'backendService': 'listend-test',
    'podCIDRs': ['10.4.0.0/24'],
    'receiverTrustedCIDRs': ['10.4.0.0/24'],
}
RECEIVER = {'LISTEN_EDGE_TRUSTED_CIDRS': '10.4.0.0/24'}


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def api(snapshot: dict) -> dict:
    return next(m for m in snapshot['pathMatchers'] if m['name'] == 'api-omi-me')


def rule_for(rules: list[dict], path: str) -> dict:
    return next(r for r in rules if r['matchRules'] == [{'fullPathMatch': path}])


def resolve(matcher: dict, path: str) -> dict:
    """{backend: weight} a request path reaches: route rules by priority, path rules exact then longest prefix."""
    found = None
    if matcher.get('routeRules'):
        for rule in sorted(matcher['routeRules'], key=lambda r: r['priority']):
            if any(
                m.get('fullPathMatch') == path or ('prefixMatch' in m and path.startswith(m['prefixMatch']))
                for m in rule['matchRules']
            ):
                found = rule
                break
    else:
        exact = [r for r in matcher['pathRules'] if path in r['paths']]
        prefixes = [
            (len(p), r)
            for r in matcher['pathRules']
            for p in r['paths']
            if p.endswith('/*') and path.startswith(p[:-1])
        ]
        found = exact[0] if exact else max(prefixes, key=lambda x: x[0])[1] if prefixes else None
    if found is None:
        return {matcher['defaultService']: 100}
    if 'service' in found:
        return {found['service']: 100}
    return {row['backendService']: row['weight'] for row in found['routeAction']['weightedBackendServices']}


def samples(snapshot: dict) -> set[str]:
    out = {'/url-map-sample-default'}
    for rule in api(snapshot).get('pathRules', []):
        out |= {p[:-1] + 'url-map-sample' if p.endswith('/*') else p for p in rule['paths']}
    for rule in api(snapshot).get('routeRules', []):
        for m in rule['matchRules']:
            out.add(m.get('fullPathMatch') or m['prefixMatch'] + 'url-map-sample')
    return out


def assert_tests_hold(snapshot: dict) -> None:
    """Google rejects an update whose tests fail: each test must reach exactly its one service."""
    for test in snapshot.get('tests', []):
        assert test['host'] == HOST
        assert resolve(api(snapshot), test['path']) == {test['service']: 100}, test


def ramp(snapshot: dict) -> list[tuple[int, dict]]:
    """(share, map) after each forward stage, applying each patch as the PATCH call does."""
    out, live = [], deepcopy(snapshot)
    for old, new in zip(SHARES, SHARES[1:]):
        live = {**live, **plan(live, INCUMBENT, old, new)}
        out.append((new, live))
    return out


def test_listen_plans_every_stage_and_its_inverse_on_route_rules():
    converted = load('converted.json')
    original = json.dumps(converted)
    stages = ramp(converted)
    assert json.dumps(converted) == original
    for share, live in stages:
        assert_tests_hold(live)
        listen = [r for r in api(live)['routeRules'] if r['matchRules'][0].get('fullPathMatch') in RULE_PATHS]
        assert len(listen) == len(RULE_PATHS)
        for rule in listen:
            expected = {SECOND_SLOT: 100} if share == 100 else {INCUMBENT: 100 - share, SECOND_SLOT: share}
            assert resolve({'routeRules': [rule]}, rule['matchRules'][0]['fullPathMatch']) == expected
        # Unrelated rules, matchers and host rules are untouched.
        others = [r for r in api(live)['routeRules'] if r not in listen]
        assert others == [
            r for r in api(converted)['routeRules'] if r['matchRules'][0].get('fullPathMatch') not in RULE_PATHS
        ]
        assert live['pathMatchers'][1] == converted['pathMatchers'][1]
        assert live['hostRules'] == converted['hostRules']
        # A weighted Listen rule carries no test; the others are unchanged.
        listen_tests = [t for t in live['tests'] if t['path'] in RULE_PATHS]
        assert len(listen_tests) == (len(RULE_PATHS) if share == 100 else 0)
        # The inverse of each stage restores the map byte for byte.
        restored = {**live, **plan(live, INCUMBENT, share, 0)}
        assert json.dumps(restored) == original
    # A full ramp leaves slot B serving; B can then roll back onto A and the map is A's again.
    _, promoted = stages[-1]
    assert {t['path']: t['service'] for t in promoted['tests'] if t['path'] in RULE_PATHS} == dict.fromkeys(
        RULE_PATHS, SECOND_SLOT
    )
    back = {**promoted, **plan(promoted, SECOND_SLOT, 0, 10)}
    back = {**back, **plan(back, SECOND_SLOT, 10, 0)}
    assert back == promoted


def test_listen_route_split_is_the_same_on_path_rules_and_route_rules():
    before, converted = load('before.json'), load('converted.json')
    paths = samples(before) | samples(converted)
    for (share, on_paths), (_, on_routes) in zip(ramp(before), ramp(converted)):
        for path in sorted(paths):
            assert resolve(api(on_paths), path) == resolve(api(on_routes), path), (share, path)


@pytest.mark.parametrize(
    'drift, error',
    [
        (
            lambda rules: rule_for(rules, '/v3/listen')['matchRules'].append({'fullPathMatch': '/v9/extra'}),
            'declared Listen paths',
        ),
        (
            lambda rules: rule_for(rules, '/v3/listen')['matchRules'][0].update(
                headerMatches=[{'headerName': ':method', 'exactMatch': 'GET'}]
            ),
            'declared Listen paths',
        ),
        (
            lambda rules: rules.append({'priority': 1, 'matchRules': [{'prefixMatch': '/v4/'}], 'service': INCUMBENT}),
            'declared Listen paths',
        ),
        (
            lambda rules: rules.append(
                {'priority': 2, 'matchRules': [{'fullPathMatch': '/v3/listen'}], 'service': INCUMBENT}
            ),
            'one rule carrying',
        ),
        (lambda rules: rules.remove(rule_for(rules, '/v4/listen')), 'one rule carrying'),
        (lambda rules: rule_for(rules, '/v4/live-words').update(service=SECOND_SLOT), 'routed alike'),
    ],
)
def test_listen_route_rules_fail_closed(drift, error):
    live = load('converted.json')
    drift(api(live)['routeRules'])
    original = deepcopy(live)
    with pytest.raises(ValueError, match=error):
        plan(live, INCUMBENT, 0, 10)
    assert live == original


def test_listen_refuses_a_matcher_holding_both_rule_kinds():
    live = load('converted.json')
    api(live)['pathRules'] = api(load('before.json'))['pathRules']
    with pytest.raises(ValueError, match='matcher'):
        plan(live, INCUMBENT, 0, 10)


def test_listend_splits_its_own_route_rule_and_inverse_restores_the_map():
    converted = load('converted.json')
    original = json.dumps(converted)
    patch = install(converted, RELAY, RECEIVER)
    assert json.dumps(converted) == original
    live = {**converted, **patch, 'fingerprint': 'installed'}
    assert_tests_hold(live)
    assert [t['path'] for t in live['tests'] if t['path'] in RULE_PATHS] == [
        '/v3/listen',
        '/v4/live-words',
        '/v4/web/listen',
    ]
    for path in sorted(samples(converted)):
        expected = resolve(api(converted), path)
        if path == '/v4/listen':
            expected = {INCUMBENT: 99, BACKEND_ROOT + 'listend-test': 1}
        assert resolve(api(live), path) == expected, path
    # The same split as on path rules, request for request.
    on_paths = {**load('before.json'), **install(load('before.json'), RELAY, RECEIVER)}
    for path in sorted(samples(converted) | samples(on_paths)):
        assert resolve(api(on_paths), path) == resolve(api(live), path), path
    restore = inverse(converted, RELAY, RECEIVER, live)
    assert json.dumps({**live, **restore, 'fingerprint': converted['fingerprint']}) == original
    with pytest.raises(ValueError, match='admitted relay route'):
        inverse(converted, RELAY, RECEIVER, {**live, 'tests': converted['tests']})


@pytest.mark.parametrize('fixture', ['before.json', 'converted.json'])
def test_listend_promotions_keep_other_paths_and_can_restore_from_every_stage(fixture):
    before = load(fixture)
    live = deepcopy(before)
    for share in (1, 25, 100):
        route = {**RELAY, 'canaryPercent': share}
        patch = install(before, route, RECEIVER) if share == 1 else advance(before, route, RECEIVER, live)
        assert patch['fingerprint'] == live['fingerprint']
        live = {**live, **patch, 'fingerprint': f'live-{share}'}
        assert_tests_hold(live)
        for path in samples(before):
            expected = resolve(api(before), path)
            if path == '/v4/listen':
                expected = {BACKEND_ROOT + RELAY['backendService']: share}
                if share < 100:
                    expected[INCUMBENT] = 100 - share
            assert resolve(api(live), path) == expected, path
        restore = inverse(before, route, RECEIVER, live)
        assert restore['fingerprint'] == live['fingerprint']
        assert {**live, **restore, 'fingerprint': before['fingerprint']} == load(fixture)
    if 'tests' in before:
        assert any(test['path'] == '/v4/listen' for test in live['tests'])


def test_listend_promotion_rejects_drift_and_skipped_stages():
    before = load('converted.json')
    live = {**before, **install(before, RELAY, RECEIVER), 'fingerprint': 'one'}
    target = {**RELAY, 'canaryPercent': 25}
    for change in ({'fingerprint': ''}, {'fingerprint': before['fingerprint']}, {'hostRules': []}, {'tests': []}):
        with pytest.raises(ValueError, match='admitted relay route'):
            advance(before, target, RECEIVER, {**live, **change})
    for change in ({'canaryPercent': 100}, {'canaryPercent': 1}, {'backendService': 'listend-other'}):
        with pytest.raises(ValueError):
            advance(before, {**target, **change}, RECEIVER, live)
    with pytest.raises(ValueError):
        advance(before, target, {**RECEIVER, 'LISTEN_EDGE_ENABLED': 'false'}, live)
    api(live)['defaultService'] = 'changed'
    with pytest.raises(ValueError, match='admitted relay route'):
        advance(before, target, RECEIVER, live)


def test_listend_route_rules_fail_closed_on_an_extra_path():
    live = load('converted.json')
    rule_for(api(live)['routeRules'], '/v4/listen')['matchRules'].append({'fullPathMatch': '/v9/extra'})
    with pytest.raises(ValueError, match='declared Listen paths'):
        install(live, RELAY, RECEIVER)


def test_readers_resolve_the_slot_on_route_rules():
    converted = load('converted.json')
    split = {**converted, **plan(converted, INCUMBENT, 0, 10)}
    listen, slot_b = INCUMBENT.rsplit('/', 1)[1], SECOND_SLOT.rsplit('/', 1)[1]
    assert routed_backend(converted, listen) and not routed_backend(converted, slot_b)
    assert routed_backend(split, listen) and routed_backend(split, slot_b)


def test_normal_selection_leaves_the_exact_listend_relay_alone():
    from scripts.listen_canary_cloud import RELEASES, select_release

    snapshot = load('converted.json')
    rules = api(snapshot)['routeRules']
    relay = rule_for(rules, '/v4/listen')
    relay['service'] = BACKEND_ROOT + 'custom-domains-api-omi-me-listend-49a4-be'
    before = deepcopy(snapshot)
    for mode in ('deploy', 'rollback'):
        assert select_release(mode, 'false', snapshot) == RELEASES[INCUMBENT]
    assert before == snapshot
    with pytest.raises(ValueError):
        select_release('weighted', 'true', snapshot)
    for change in ({'routeAction': {'weightedBackendServices': []}}, {'matchRules': [{'prefixMatch': '/v4/listen'}]}):
        with pytest.raises(ValueError):
            select_release('deploy', 'false', snapshot_with_change(snapshot, change))
    rules.append(deepcopy(relay))
    with pytest.raises(ValueError):
        select_release('deploy', 'false', snapshot)


def snapshot_with_change(snapshot, change):
    changed = deepcopy(snapshot)
    rule_for(api(changed)['routeRules'], '/v4/listen').update(change)
    return changed
