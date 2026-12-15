"""Pusher's production HTTP guard distinguishes healthy, errors, and darkness."""

from __future__ import annotations

import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'verify_pusher_http_guard.py'
NOW = 1_800_000_000.0


@pytest.fixture(scope='module')
def guard() -> SimpleNamespace:
    return SimpleNamespace(**runpy.run_path(str(SCRIPT)))


def _vector(samples, *, status='success'):
    return {'status': status, 'data': {'resultType': 'vector', 'result': samples}}


def _sample(value, **labels):
    return {'metric': labels, 'value': [NOW, str(value)]}


def _http(guard, *, total=1000, errors=0):
    return _vector([_sample(total - errors, status_class='2xx'), _sample(errors, status_class='5xx')])


def _run(guard, http, freshness=None, *, errors=0, ready=32, desired=32, restarts=0, now=NOW):
    freshness = _vector([_sample(now - 15)]) if freshness is None else freshness
    queries = {
        guard.HTTP_QUERY: http,
        guard.FRESHNESS_QUERY: freshness,
        guard.RESTARTS_QUERY: _vector([] if restarts is None else [_sample(restarts)]),
    }
    return guard.run_guard(queries.__getitem__, lambda: (ready, desired), lambda: errors, end=now)


def test_queries_use_only_the_primary_managed_pusher_job(guard):
    assert 'omi_pusher_http_requests_total' in guard.HTTP_QUERY
    assert 'job="prod-omi-pusher"' in guard.HTTP_QUERY
    assert '15m' in guard.HTTP_QUERY
    assert 'prod-omi-pusher-bulk' not in guard.HTTP_QUERY
    assert 'internal_http_lb_rule' not in guard.HTTP_QUERY
    assert 'timestamp(' in guard.FRESHNESS_QUERY


def test_nonzero_http_denominator_and_zero_5xx_pass_without_fallback(guard):
    result = _run(guard, _http(guard), errors=99)

    assert result.verdict == 'PASS'
    assert result.source == 'http'
    assert result.requests == 1000
    assert result.errors_5xx == 0
    assert result.error_rate == 0
    assert result.container_errors is None


def test_measured_http_5xx_fails_without_masking_it_with_healthy_fallback(guard):
    called = False

    def error_count():
        nonlocal called
        called = True
        return 0

    queries = {
        guard.HTTP_QUERY: _http(guard, total=100, errors=2),
        guard.FRESHNESS_QUERY: _vector([_sample(NOW - 15)]),
    }
    result = guard.run_guard(queries.__getitem__, lambda: (32, 32), error_count, end=NOW)

    assert result.verdict == 'FAIL'
    assert result.source == 'http'
    assert result.error_rate == 0.02
    assert not called


@pytest.mark.parametrize(
    'http',
    [
        _vector([]),
        _vector([], status='error'),
        _vector([_sample(0, status_class='2xx'), _sample(0, status_class='5xx')]),
        _vector([_sample(100, status_class='2xx')]),
    ],
)
def test_missing_zero_or_incomplete_http_telemetry_uses_healthy_fallback(guard, http):
    result = _run(guard, http)

    assert result.verdict == 'PASS'
    assert result.source == 'container-readiness-fallback'
    assert result.ready_replicas == result.desired_replicas == 32
    assert result.container_restarts == 0
    assert result.container_errors == 0


def test_stale_http_telemetry_uses_healthy_fallback(guard):
    result = _run(
        guard,
        _http(guard),
        freshness=_vector([_sample(NOW - 121)]),
    )

    assert result.verdict == 'PASS'
    assert result.source == 'container-readiness-fallback'
    assert result.latest_sample_age_seconds == 121


@pytest.mark.parametrize(
    ('ready', 'desired', 'restarts', 'errors', 'finding'),
    [
        (31, 32, 0, 0, 'Ready replicas'),
        (0, 0, 0, 0, 'Ready replicas'),
        (32, 32, 1, 0, 'restarted'),
        (32, 32, 0, 1, 'ERROR logs'),
    ],
)
def test_unhealthy_fallback_fails_closed(guard, ready, desired, restarts, errors, finding):
    result = _run(guard, _vector([]), errors=errors, ready=ready, desired=desired, restarts=restarts)

    assert result.verdict == 'FAIL'
    assert result.source == 'container-readiness-fallback'
    assert any(finding in item for item in result.findings)


def test_missing_fallback_telemetry_fails_closed(guard):
    result = _run(guard, _vector([]), restarts=None)

    assert result.verdict == 'FAIL'
    assert result.ready_replicas is None
    assert any('fallback telemetry is missing' in item for item in result.findings)


def test_future_http_sample_fails_instead_of_falling_back(guard):
    result = _run(
        guard,
        _http(guard),
        freshness=_vector([_sample(NOW + 31)]),
    )

    assert result.verdict == 'FAIL'
    assert result.source == 'http'


def test_malformed_status_class_fails_closed(guard):
    result = _run(guard, _vector([_sample(10, status_class='uid-123')]))

    assert result.verdict == 'FAIL'
    assert result.source == 'http'
