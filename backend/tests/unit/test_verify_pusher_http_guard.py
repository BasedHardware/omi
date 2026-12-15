"""Pusher's production HTTP guard distinguishes healthy, errors, and unavailable evidence."""

from __future__ import annotations

import json
import runpy
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'verify_pusher_http_guard.py'
NOW = 1_800_000_000.0
PODS = {'pusher-one', 'pusher-two'}


@pytest.fixture(scope='module')
def guard() -> SimpleNamespace:
    namespace = runpy.run_path(str(SCRIPT))
    return SimpleNamespace(**namespace, scrape_query=sys.modules["pusher_request_guard"].scrape_query)


def _vector(samples, *, status='success'):
    return {'status': status, 'data': {'resultType': 'vector', 'result': samples}}


def _sample(value, **labels):
    return {'metric': labels, 'value': [NOW, str(value)]}


def _http(*, total=1000, errors=0, pods=PODS):
    by_class = {'1xx': 0, '2xx': (total - errors) / len(pods), '3xx': 0, '4xx': 0, '5xx': errors / len(pods)}
    return _vector([_sample(count, pod=pod, status_class=status) for pod in pods for status, count in by_class.items()])


def _queries(guard, http, scrapes, restarts):
    selector = guard.selector_for(PODS)
    return {
        guard.http_query(selector): http,
        guard.scrape_query(selector): (
            scrapes if scrapes is not None else _vector([_sample(15, pod=pod) for pod in PODS])
        ),
        guard.restarts_query(PODS): _vector([] if restarts is None else [_sample(restarts)]),
    }


def _run(guard, http, scrapes=None, *, errors=0, ready=2, desired=2, restarts=0):
    queries = _queries(guard, http, scrapes, restarts)
    return guard.run_guard(queries.__getitem__, PODS, lambda: (ready, desired), lambda: errors)


def test_queries_use_only_the_primary_managed_pusher_job_and_serving_pods(guard):
    selector = guard.selector_for(PODS)
    query = guard.http_query(selector)
    assert 'omi_pusher_http_requests_total' in query
    assert 'job="prod-omi-pusher"' in query
    assert '15m' in query
    assert 'prod-omi-pusher-bulk' not in query
    assert 'internal_http_lb_rule' not in query
    assert 'pod=~"pusher-one|pusher-two"' in query
    assert 'count_over_time(' in query
    scrapes = guard.scrape_query(selector)
    assert 'timestamp(' in scrapes
    assert 'min_over_time(' in scrapes
    assert 'count_over_time(' in scrapes


def test_nonzero_http_denominator_and_zero_5xx_pass_without_diagnostics(guard):
    result = _run(guard, _http(), errors=99)

    assert result.verdict == 'PASS'
    assert result.source == 'http'
    assert result.requests == 1000
    assert result.errors_5xx == 0
    assert result.error_rate == 0
    assert result.oldest_scrape_age_seconds == 15
    assert result.container_errors is None


def test_measured_http_5xx_fails_without_diagnostics(guard):
    def unexpected_diagnostic():
        pytest.fail('measured 5xx regression triggered diagnostics')

    queries = _queries(guard, _http(total=100, errors=2), scrapes=None, restarts=0)
    result = guard.run_guard(queries.__getitem__, PODS, unexpected_diagnostic, unexpected_diagnostic)

    assert result.verdict == 'FAIL'
    assert result.source == 'http'
    assert result.error_rate == 0.02


@pytest.mark.parametrize(
    'http',
    [
        _vector([]),
        _vector([], status='error'),
        _http(total=0),
        _vector([_sample(100, status_class='2xx', pod='pusher-one')]),
        _http(pods={'pusher-one'}),
    ],
)
def test_clean_diagnostics_do_not_pass_missing_zero_or_partial_http_evidence(guard, http):
    result = _run(guard, http)

    assert result.verdict == 'UNAVAILABLE'
    assert result.source == 'http-with-container-readiness-diagnostics'
    assert result.ready_replicas == result.desired_replicas == 2
    assert result.container_restarts == 0
    assert result.container_errors == 0


@pytest.mark.parametrize(
    'rows',
    [
        [_sample(15, pod='pusher-one')],
        [_sample(15, pod='pusher-one'), _sample(121, pod='pusher-two')],
        [_sample(15, pod='pusher-one'), _sample(-31, pod='pusher-two')],
    ],
)
def test_stale_or_missing_scrape_for_one_serving_pod_blocks_pass(guard, rows):
    result = _run(guard, _http(), scrapes=_vector(rows))

    assert result.verdict == 'UNAVAILABLE'
    assert 'Pusher scrape coverage is incomplete or stale' in result.findings


@pytest.mark.parametrize(
    ('ready', 'desired', 'restarts', 'errors', 'finding'),
    [
        (1, 2, 0, 0, 'Ready replicas'),
        (0, 0, 0, 0, 'Ready replicas'),
        (2, 2, 1, 0, 'restarted'),
        (2, 2, 0, 1, 'ERROR logs'),
    ],
)
def test_unhealthy_diagnostics_fail_closed(guard, ready, desired, restarts, errors, finding):
    result = _run(guard, _vector([]), errors=errors, ready=ready, desired=desired, restarts=restarts)

    assert result.verdict == 'FAIL'
    assert result.source == 'http-with-container-readiness-diagnostics'
    assert any(finding in item for item in result.findings)


def test_missing_container_diagnostics_fail_closed(guard):
    result = _run(guard, _vector([]), restarts=None)

    assert result.verdict == 'UNAVAILABLE'
    assert result.ready_replicas is None
    assert any('diagnostics are missing' in item for item in result.findings)


def test_malformed_status_class_fails_closed(guard):
    result = _run(guard, _vector([_sample(10, status_class='uid-123', pod='pusher-one')]))

    assert result.verdict == 'FAIL'
    assert result.source == 'http'


def test_full_chart_cli_queries_the_settled_rollout_window_and_refuses_empty_http(guard, monkeypatch, tmp_path, capsys):
    rollout_completed = int(NOW - 10)
    recorded_at = datetime.fromtimestamp(NOW - 5, timezone.utc).isoformat()
    identity = {'pods': [{'name': pod} for pod in sorted(PODS)], 'ready_replicas': 2, 'replicas': 2}
    receipt = tmp_path / 'receipt.json'
    receipt.write_text(
        json.dumps(
            {
                'image': {'repository': 'pusher', 'digest': 'sha256:digest'},
                'live_identity': identity,
                'recorded_at': recorded_at,
            }
        )
    )
    monkeypatch.setattr(
        sys,
        'argv',
        [
            str(SCRIPT),
            '--rollout-completed-at',
            str(rollout_completed),
            '--deployment-receipt',
            str(receipt),
        ],
    )
    namespace = guard.main.__globals__
    state = {'time': NOW}
    queries = _queries(guard, _vector([]), scrapes=None, restarts=0)
    seen_ends = []

    def sleep(seconds):
        state['time'] += seconds

    def query(expression, end):
        assert state['time'] >= end + guard.SETTLE_SECONDS
        seen_ends.append(end)
        return queries[expression]

    diagnostic_windows = []

    def container_errors(_project, end, pods):
        diagnostic_windows.append((end, pods))
        return 0

    monkeypatch.setitem(namespace, 'time', SimpleNamespace(time=lambda: state['time'], sleep=sleep))
    monkeypatch.setitem(namespace, 'Prometheus', lambda _project: SimpleNamespace(query=query))
    monkeypatch.setitem(namespace, 'read_live_identity', lambda _image: identity)
    monkeypatch.setitem(namespace, 'container_error_count', container_errors)

    end = int(NOW - 5) + 1 + guard.WINDOW_SECONDS
    assert guard.main() == 1
    assert seen_ends == [end, end]
    assert diagnostic_windows == [(end, PODS)]
    assert json.loads(capsys.readouterr().out)['verdict'] == 'UNAVAILABLE'
