"""Offline generator and replay regressions."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import canary
import inversion
import urlmap
import wave_plan
from test_urlmap import INTEGRATION, SYNC, live

GO = [{'method': 'GET', 'path': '/v1/things/latest'}, {'method': 'GET', 'path': '/{$}'}]
PYTHON = [{'method': 'GET', 'path': '/v1/things/{id}'}, {'method': 'POST', 'path': '/v1/things/{id}/set'},
          {'method': 'GET', 'path': '/v1/other/{rest:path}'}, {'method': 'GET', 'path': '/v1/mcp'}]


def staged():
    before = wave_plan.convert(live())
    canary._matcher(before)['routeRules'].insert(0, urlmap.managed_rule(
        [('GET', '/v1/things/latest', {'queryParameterMatches': [{'name': 'ok', 'exactMatch': '1'}]})],
        10, 'example', 10, canary.INCUMBENT, canary.TARGET))
    return before


def test_websocket_route_stays_on_python_after_inversion():
    python = PYTHON + [{'method': 'GET', 'path': '/v2/voice-message/transcribe-stream'}]
    after = wave_plan.go_default(staged(), GO, python)
    assert urlmap.resolve(canary._matcher(after), 'GET', '/v2/voice-message/transcribe-stream') == {
        'service': canary.INCUMBENT
    }


def test_order_split_cors_unknown_and_nested_wildcard():
    before = staged()
    saved = deepcopy(before)
    after = wave_plan.go_default(before, GO, PYTHON)
    assert before == saved
    a, b = map(canary._matcher, (before, after))
    assert b['defaultService'] == canary.TARGET and after['fingerprint'] == before['fingerprint']
    assert {'prefixMatch': '/v1/things/'} in [m for r in b['routeRules'] for m in r['matchRules']]
    for path in ['/', '/v1/things/latest?ok=1', '/v1/things/latest', '/v1/things/a/set',
                 '/v1/other/x/y', '/v1/other/', '/v1/mcp', '/v2/sync-local-files']:
        for method in urlmap.METHODS:
            assert urlmap.resolve(a, method, path) == urlmap.resolve(b, method, path)
    assert urlmap.resolve(b, 'OPTIONS', '/new') == {'service': canary.INCUMBENT}
    assert urlmap.resolve(b, 'GET', '/v1/things-else') == {'service': canary.TARGET}
    assert urlmap.resolve(b, 'GET', '/v1/mcp') == {'service': INTEGRATION}
    assert urlmap.resolve(b, 'POST', '/v2/sync-local-files') == {'service': SYNC}


def test_python_promotion_stops_until_live_map_covers_candidate(tmp_path, capsys):
    candidate = PYTHON + [{'method': 'POST', 'path': '/v1/telemetry/auth-storage-starts'}]
    snapshot, dump = tmp_path / 'live.json', tmp_path / 'python.json'
    args = ['guard-python', str(snapshot), str(dump)]
    dump.write_text(json.dumps(candidate))
    snapshot.write_text(json.dumps(wave_plan.go_default(wave_plan.convert(live()), GO, PYTHON)))
    with pytest.raises(SystemExit) as stop:
        wave_plan.main(args)
    assert stop.value.code != 0
    assert 'POST /v1/telemetry/auth-storage-starts' in capsys.readouterr().err
    snapshot.write_text(json.dumps(wave_plan.go_default(wave_plan.convert(live()), GO, candidate)))
    assert wave_plan.main(args) == 0


def test_python_fallback_checks_entire_template_and_ignores_conditional_rules():
    snapshot = wave_plan.go_default(wave_plan.convert(live()), GO, PYTHON)
    inversion.guard_python(snapshot, PYTHON + [{'method': 'POST', 'path': '/v1/things/new'}])
    with pytest.raises(ValueError, match='Uncovered routes'):
        inversion.guard_python(snapshot, [{'method': 'GET', 'path': '/v1/{resource}/latest'}])
    rules = canary._matcher(snapshot)['routeRules']
    rule = next(r for r in rules if {'prefixMatch': '/v1/things/'} in r['matchRules'])
    rule['matchRules'][0]['headerMatches'] = [{'headerName': ':method', 'exactMatch': 'GET'}]
    with pytest.raises(ValueError, match='POST /v1/things'):
        inversion.guard_python(snapshot, PYTHON)
    with pytest.raises(ValueError, match='empty'):
        inversion.guard_python(snapshot, [])


def test_python_promotion_respects_wave_priority_method_and_reviewed_pattern():
    source = wave_plan.convert(live())
    wave = wave_plan.wave('2B')
    rule = urlmap.managed_rule(wave_plan.routes(wave), wave_plan.priority('2B'), wave_plan.description('2B'),
                               100, canary.INCUMBENT, canary.TARGET)
    canary._matcher(source)['routeRules'].append(rule)
    path = '/v1/action-items/shared/{token}/copy'
    reviewed = '/v1/frame-requests/temporary/{token}/image'
    snapshot = wave_plan.go_default(source, GO, PYTHON)
    matcher = canary._matcher(snapshot)
    contracts = wave_plan.python_wave_contracts()
    assert urlmap.resolve(matcher, 'GET', path.replace('{token}', 'abc')) == {'service': canary.TARGET}
    candidate = [{'method': 'GET', 'path': path}]
    with pytest.raises(ValueError, match='GET /v1/action-items/shared'):
        inversion.guard_python(snapshot, candidate, contracts)
    inversion.guard_python(snapshot, [{'method': 'POST', 'path': path}, {'method': 'GET', 'path': reviewed}], contracts)
    # A higher-priority Python guard wins even when the JSON array is unsorted.
    matcher['routeRules'].append({'priority': 99, 'service': canary.INCUMBENT,
                                  'matchRules': urlmap.native_matches([('GET', path)])})
    inversion.guard_python(snapshot, candidate, contracts)


def test_python_catch_all_covers_nested_templates():
    proxy = [{'method': 'POST', 'path': '/v1/proxy/gemini/{rest:path}'}]
    snapshot = wave_plan.go_default(wave_plan.convert(live()), GO, proxy)
    inversion.guard_python(snapshot, proxy + [{'method': 'GET', 'path': '/v1/proxy/gemini/{model}/status'}])
    assert inversion.template_covers('/a/{id=*}', '/a/*')
    assert not inversion.template_covers('/a/{id=*}', '/a/**')
    assert not inversion.template_covers('/a/**', '/ab/*')


def test_diff_cli_binds_candidate_and_replays_query(tmp_path, capsys):
    def write(name, data):
        (tmp_path / name).write_text(json.dumps(data))
        return str(tmp_path / name)

    args = ['--apid', write('go', GO), '--python', write('py', PYTHON)]
    source = write('map', {**staged(), 'kind': 'compute#urlMap', 'status': {}})
    assert wave_plan.main(['convert', source, '--default-backend', 'apid', *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert 'kind' not in result and 'status' not in result
    rows = write('rows', {'method': 'GET', 'path': '/v1/things/latest', 'query': 'ok=1',
                          'headers': [['x-synthetic', 'private-example']]})
    cmd = ['diff', source, write('out', result), *args, '--replay', rows]
    assert wave_plan.main(cmd) == 0
    assert json.loads(capsys.readouterr().out)['routeMoves'] == 0
    canary._matcher(result)['routeRules'].pop(0)
    write('out', result)
    assert wave_plan.main(cmd) == 1
    report = capsys.readouterr().out
    assert json.loads(report)['routeMoves'] > 0
    assert 'private-example' not in report
    Path(rows).write_text('')
    with pytest.raises(SystemExit):
        wave_plan.main(cmd)


@pytest.mark.parametrize('size,template', [(901, False), (91, True)])
def test_refuse_inversion_over_budget(size, template):
    routes = [{'method': 'GET', 'path': f'/r/{i}' + ('/{id}' if template else '')} for i in range(size)]
    with pytest.raises(ValueError, match='over its limits'):
        wave_plan.go_default(live(), GO, routes)


def test_predicates_and_existing_rules_count_against_budget():
    before = staged()
    canary._matcher(before)['routeRules'][0]['matchRules'] *= 298
    with pytest.raises(ValueError, match='predicates'):
        wave_plan.go_default(before, GO, PYTHON)


def test_missing_inventory_and_unsafe_options_refused():
    with pytest.raises(ValueError, match='route dumps'):
        wave_plan.go_default(staged(), GO, [])
    with pytest.raises(ValueError, match=r'OPTIONS.*canary[.]plan[(]saved, 100, 100[)]'):
        wave_plan.go_default(live(canary.rule(100)), GO, PYTHON)
    with pytest.raises(ValueError, match='unsupported'):
        inversion.pattern('/v1/{id:int}')


def test_generated_fallback_survives_wave_readback_and_inverse():
    before = wave_plan.convert(live())
    canary._matcher(before)['routeRules'].append(urlmap.managed_rule(
        canary.ROUTES, canary.PRIORITY, canary.DESCRIPTION, 10, canary.INCUMBENT, canary.TARGET))
    routes = [{'method': 'GET', 'path': canary.PATH}]
    after = wave_plan.go_default(before, routes, routes + PYTHON)
    assert canary.current_weight(after) == 10
    matcher = canary._matcher(after)
    rolled = urlmap.managed_plan(matcher, canary.ROUTES, canary.PRIORITY, canary.DESCRIPTION,
                                 0, canary.INCUMBENT, canary.TARGET)
    assert urlmap.resolve(rolled, 'GET', canary.PATH) == {'service': canary.INCUMBENT}
    tests = urlmap.tests(canary.CONTRACT['host'], rolled)
    assert tests and not urlmap.test_failures(canary.CONTRACT['host'], rolled, tests)


def test_wider_wave_prefix_keeps_its_inverse_after_conversion():
    routes = [('GET', '/v1/example/*')]
    before = wave_plan.convert(live())
    canary._matcher(before)['routeRules'].append(urlmap.managed_rule(
        routes, 10, 'prefix wave', 100, canary.INCUMBENT, canary.TARGET))
    dump = [{'method': 'GET', 'path': '/v1/example/{id}/image'}]
    after = wave_plan.go_default(before, dump, PYTHON)
    assert urlmap.managed_weight(canary._matcher(after), routes, 10, 'prefix wave',
                                 (0, 10, 100), canary.INCUMBENT, canary.TARGET) == 100


def test_guard_cli_with_both_route_dumps_before_and_after_inversion(tmp_path, capsys):
    before = wave_plan.convert(live(canary.rule(100)))
    before.update(canary.plan(before, 100, 100))
    go = [{'method': 'GET', 'path': canary.PATH, 'unit': 'updates'}]
    manifest = {'kind': 'Deployment', 'spec': {'template': {'spec': {
        'containers': [{'args': ['--allowlist=updates']}],
    }}}}

    def write(name, data):
        (tmp_path / name).write_text(json.dumps(data))
        return str(tmp_path / name)

    dumps = ['--apid', write('go', go), '--python', write('python', PYTHON)]
    for snapshot in (before, wave_plan.go_default(before, go, PYTHON)):
        cmd = ['guard', write('map', snapshot), write('manifest', manifest)]
        assert wave_plan.main([*cmd, *dumps]) == 0
        assert json.loads(capsys.readouterr().out)['routed'] == ['updates']
    for incomplete in (dumps[:2], dumps[2:]):
        with pytest.raises(SystemExit) as exc:
            wave_plan.main([*cmd, *incomplete])
        assert exc.value.code == 2
        assert 'both --apid and --python' in capsys.readouterr().err


def test_guard_inverted_canary_and_dark_route():
    before = wave_plan.convert(live(canary.rule(100)))
    before.update(canary.plan(before, 100, 100))
    go = [{'method': 'GET', 'path': canary.PATH, 'unit': 'updates'},
          {'method': 'GET', 'path': '/dark/{id}', 'unit': 'dark'}]
    after = wave_plan.go_default(before, go, PYTHON)
    assert wave_plan.guard(after, ['updates'], apid=go, python=PYTHON)['routed'] == ['updates']
    with pytest.raises(ValueError, match='drop routed units.*updates'):
        wave_plan.guard(after, [], apid=go, python=PYTHON)
    with pytest.raises(ValueError, match='route dumps'):
        wave_plan.guard(after, ['updates'])
    with pytest.raises(ValueError, match='expected Go route'):
        wave_plan.guard(after, ['updates'], apid=[dict(go[0], unit='other'), go[1]], python=PYTHON)
    rules = canary._matcher(after)['routeRules']
    rules.remove(next(r for r in rules if r['matchRules'] == [{'pathTemplateMatch': '/dark/*'}]))
    with pytest.raises(ValueError, match='unproven apid default'):
        wave_plan.guard(after, ['updates', 'dark'], apid=go, python=PYTHON)


def test_inverted_guard_checks_another_unit_under_a_wave_prefix():
    before = wave_plan.convert(live())
    wave = wave_plan.wave('2B')
    canary._matcher(before)['routeRules'].append(urlmap.managed_rule(
        wave_plan.routes(wave), wave_plan.priority('2B'), wave_plan.description('2B'),
        100, canary.INCUMBENT, canary.TARGET))
    go = [{'method': r['method'], 'path': r['pattern'], 'unit': r['unit']} for r in wave['routes']]
    go.append({'method': 'GET', 'path': '/v2/desktop/releases/{id}/extra', 'unit': 'extra'})
    after = wave_plan.go_default(before, go, PYTHON)
    with pytest.raises(ValueError, match='drop routed units.*extra'):
        wave_plan.guard(after, wave['allowlist'], apid=go, python=PYTHON)


@pytest.mark.parametrize('name', ['mcp-hosted', 'D1'])
def test_inverted_guard_respects_incumbent_and_earlier_exclusions(name):
    before = wave_plan.convert(live())
    matcher = canary._matcher(before)
    wave = wave_plan.wave(name)
    if name == 'D1':
        matcher['routeRules'].append(wave_plan.before_poll_rule(wave, canary.INCUMBENT))
    matcher.update(urlmap.managed_plan(
        matcher, wave_plan.routes(wave), wave_plan.priority(name), wave_plan.description(name),
        100, wave_plan.incumbent(wave), canary.TARGET, wave_plan.guards(wave), wave_plan.guard_priority(name),
        method_only='incumbentBackendService' in wave))
    go = [{'method': r['method'], 'path': r['pattern'], 'unit': r['unit']} for r in wave['routes']]
    go.append({'method': 'GET', 'path': '/v1/conversations/live', 'unit': 'convwrite'})
    after = wave_plan.go_default(before, go, PYTHON)
    result = wave_plan.guard(after, wave['allowlist'], apid=go, python=PYTHON)
    assert result['routed'] == sorted({r['unit'] for r in wave['routes']})
