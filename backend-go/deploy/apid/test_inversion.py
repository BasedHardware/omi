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


def test_diff_cli_binds_candidate_and_replays_query(tmp_path, capsys):
    def write(name, data):
        (tmp_path / name).write_text(json.dumps(data))
        return str(tmp_path / name)

    args = ['--apid', write('go', GO), '--python', write('py', PYTHON)]
    source = write('map', {**staged(), 'kind': 'compute#urlMap'})
    assert wave_plan.main(['convert', source, '--default-backend', 'apid', *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert 'kind' not in result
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
    with pytest.raises(ValueError, match='OPTIONS'):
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
