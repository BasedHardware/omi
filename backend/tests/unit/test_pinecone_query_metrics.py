"""Query accounting preserves outcomes and never exports tenant identifiers."""

import ast
from http import HTTPStatus
from pathlib import Path
import re
from types import SimpleNamespace

import httpx
from pinecone.core.openapi.db_data.model.query_response import QueryResponse
from pinecone.core.openapi.db_data.model.usage import Usage
from pinecone.exceptions import (
    ForbiddenException,
    NotFoundException,
    PineconeApiException,
    PineconeProtocolError,
    ServiceException,
    UnauthorizedException,
)
import pytest
from prometheus_client import CollectorRegistry, Counter, generate_latest
import urllib3.exceptions
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from database import pinecone_partition_index as adapter
from database import pinecone_query_metrics as metrics


@pytest.fixture
def registry(monkeypatch):
    registry = CollectorRegistry()
    for name, original in (
        ('QUERIES', metrics.QUERIES),
        ('QUERY_ERRORS', metrics.QUERY_ERRORS),
        ('READ_UNITS', metrics.READ_UNITS),
        ('MISSING_USAGE', metrics.MISSING_USAGE),
        ('METERING_ERRORS', metrics.METERING_ERRORS),
    ):
        monkeypatch.setattr(
            metrics, name, Counter(original._name, original._documentation, original._labelnames, registry=registry)
        )
    return registry


def sample(registry, name, family='ns1', route_mode='legacy', caller='query_vectors', **extra):
    return registry.get_sample_value(name, {'family': family, 'route_mode': route_mode, 'caller': caller, **extra})


@pytest.mark.parametrize('partitioned', [False, True])
@pytest.mark.parametrize(
    'response',
    [
        {'matches': [], 'usage': {'read_units': 2}},
        SimpleNamespace(usage=SimpleNamespace(read_units=2)),
    ],
)
def test_response_shapes_and_units(registry, response, partitioned):
    route = 'ns1-p1-private-bucket' if partitioned else 'ns1'
    metrics.record_query('ns1', route, 'query_vectors', response, succeeded=True)
    mode = 'partitioned' if partitioned else 'legacy'
    assert sample(registry, 'omi_pinecone_queries_total', route_mode=mode) == 1
    assert sample(registry, 'omi_pinecone_read_units_total', route_mode=mode) == 2
    assert b'private-bucket' not in generate_latest(registry)


@pytest.mark.parametrize(
    'response',
    [{}, {'usage': None}, {'usage': {}}, SimpleNamespace(), QueryResponse(matches=[]), QueryResponse(usage=Usage())],
)
def test_missing_usage_counts_query_without_inventing_units(registry, response):
    metrics.record_query('ns1', 'ns1', 'query_vectors', response, succeeded=True)
    assert sample(registry, 'omi_pinecone_queries_total') == 1
    assert sample(registry, 'omi_pinecone_query_missing_usage_total') == 1
    assert sample(registry, 'omi_pinecone_read_units_total') is None


@pytest.mark.parametrize('units', [-1, 0.25, 1.5, 1.0, float('inf'), float('nan'), '1', True])
def test_invalid_usage_is_swallowed_and_counted(registry, units):
    metrics.record_query('ns1', 'ns1', 'query_vectors', {'usage': {'read_units': units}}, succeeded=True)
    assert sample(registry, 'omi_pinecone_queries_total') == 1
    assert sample(registry, 'omi_pinecone_read_units_total') is None
    assert registry.get_sample_value('omi_pinecone_query_metering_errors_total') == 1


def test_zero_units_is_not_missing(registry):
    metrics.record_query('ns1', 'ns1', 'query_vectors', {'usage': {'read_units': 0}}, succeeded=True)
    assert sample(registry, 'omi_pinecone_read_units_total') == 0
    assert sample(registry, 'omi_pinecone_query_missing_usage_total') is None


def test_pinned_sdk_usage_object(registry):
    response = QueryResponse(matches=[], namespace='ns1', usage=Usage(read_units=2))
    metrics.record_query('ns1', 'ns1', 'query_vectors', response, succeeded=True)
    assert sample(registry, 'omi_pinecone_read_units_total') == 2


def test_unknown_labels_are_bounded(registry):
    for number in range(100):
        metrics.record_query(
            f'owner-family-{number}', f'private-route-{number}', f'private-caller-{number}', {}, succeeded=True
        )
    assert sample(registry, 'omi_pinecone_queries_total', 'other', 'partitioned', 'other') == 100
    output = generate_latest(registry)
    assert b'private-' not in output and b'owner-family-' not in output


@pytest.mark.parametrize('failure', [False, True])
def test_owner_boundary_preserves_result_or_exception_and_consumes_caller(registry, monkeypatch, failure):
    response = {'matches': [], 'usage': {'read_units': 3}}
    error = RuntimeError('provider unavailable')
    calls = []

    def query(**kwargs):
        calls.append(kwargs)
        if failure:
            raise error
        return response

    scoped = adapter.OwnerIndex(SimpleNamespace(query=query), 'synthetic-owner', index_name='test-index')
    monkeypatch.setattr(scoped, '_route', lambda family: 'ns1-p1-bucket')
    if failure:
        with pytest.raises(RuntimeError) as caught:
            scoped.query(namespace='ns1', caller='query_vectors', filter={'uid': 'synthetic-owner'}, top_k=1)
        assert caught.value is error
    else:
        assert (
            scoped.query(namespace='ns1', caller='query_vectors', filter={'uid': 'synthetic-owner'}, top_k=1)
            is response
        )
    assert calls == [{'namespace': 'ns1-p1-bucket', 'filter': {'uid': 'synthetic-owner'}, 'top_k': 1}]
    assert sample(registry, 'omi_pinecone_queries_total', route_mode='partitioned') == 1
    assert sample(registry, 'omi_pinecone_read_units_total', route_mode='partitioned') == (None if failure else 3)
    assert sample(registry, 'omi_pinecone_query_missing_usage_total', route_mode='partitioned') is None
    assert sample(registry, 'omi_pinecone_query_errors_total', route_mode='partitioned', status_class='other') == (
        1 if failure else None
    )


@pytest.mark.parametrize(
    ('error', 'expected'),
    [
        (PineconeApiException(status=429, reason='Too Many Requests'), '429'),
        (PineconeApiException(status=HTTPStatus.TOO_MANY_REQUESTS, reason='Too Many Requests'), '429'),
        (PineconeApiException(status=400, reason='Bad Request'), '4xx'),
        (UnauthorizedException(status=401, reason='Unauthorized'), '4xx'),
        (ForbiddenException(status=403, reason='Forbidden'), '4xx'),
        (NotFoundException(status=404, reason='Not Found'), '4xx'),
        (ServiceException(status=500, reason='Internal Server Error'), '5xx'),
        (ServiceException(status=502, reason='Bad Gateway'), '5xx'),
        (ServiceException(status=503, reason='Service Unavailable'), '5xx'),
        (ServiceException(status=504, reason='Gateway Timeout'), '5xx'),
        (
            httpx.HTTPStatusError(
                'rate limited',
                request=httpx.Request('POST', 'https://example.invalid/query'),
                response=httpx.Response(429),
            ),
            '429',
        ),
        (TimeoutError('timed out'), 'timeout'),
        (urllib3.exceptions.ReadTimeoutError(None, 'https://example.invalid/query', 'read timed out'), 'timeout'),
        (urllib3.exceptions.ConnectTimeoutError(None, 'https://example.invalid/query', 'connect timed out'), 'timeout'),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ReadTimeoutError(None, 'https://example.invalid/query', 'read timed out'),
            ),
            'timeout',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many 500 error responses'),
            ),
            '5xx',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many 502 error responses'),
            ),
            '5xx',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many 503 error responses'),
            ),
            '5xx',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many 504 error responses'),
            ),
            '5xx',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many 429 error responses'),
            ),
            '429',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.ResponseError('too many error responses'),
            ),
            'other',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.NewConnectionError(None, 'Connection refused'),
            ),
            'other',
        ),
        (
            urllib3.exceptions.MaxRetryError(
                None,
                'https://example.invalid/query',
                reason=urllib3.exceptions.NameResolutionError('example.invalid', None, OSError('dns failed')),
            ),
            'other',
        ),
        (httpx.ReadTimeout('read timed out'), 'timeout'),
        (PineconeProtocolError('protocol error'), 'other'),
        (RuntimeError('too many 503 error responses'), 'other'),
        (RuntimeError('HTTP 429 Too Many Requests uid=secret-owner query=secret-text'), 'other'),
        (None, 'other'),
    ],
)
def test_query_error_status_classification(error, expected):
    status_class = metrics.classify_query_error(error)
    assert status_class == expected
    assert status_class in metrics.STATUS_CLASSES


def test_query_error_classification_checks_http_resp_cause_and_rejects_invalid_status():
    class _HttpRespOnlyError(Exception):
        http_resp = SimpleNamespace(status=429)

    assert metrics.classify_query_error(_HttpRespOnlyError()) == '429'

    class _ResponseStatusOnlyError(Exception):
        response = SimpleNamespace(status=503)

    assert metrics.classify_query_error(_ResponseStatusOnlyError()) == '5xx'

    class _InvalidStatusError(Exception):
        def __init__(self, status):
            self.status = status

    for invalid in (True, False, '429', 200, 302, 999):
        assert metrics.classify_query_error(_InvalidStatusError(invalid)) == 'other'

    # Explicit __cause__ propagates; implicit __context__ does not misclassify an unrelated error.
    wrapped = RuntimeError('query failed')
    wrapped.__cause__ = PineconeApiException(status=429, reason='Too Many Requests')
    assert metrics.classify_query_error(wrapped) == '429'

    unrelated = RuntimeError('unrelated bug')
    unrelated.__context__ = PineconeApiException(status=429, reason='Too Many Requests')
    assert metrics.classify_query_error(unrelated) == 'other'

    # Cyclic __cause__ links terminate safely.
    first, second = RuntimeError('a'), RuntimeError('b')
    first.__cause__ = second
    second.__cause__ = first
    assert metrics.classify_query_error(first) == 'other'


def test_owner_index_query_records_provider_429_without_pii(registry, monkeypatch):
    error = PineconeApiException(status=429, reason='Too Many Requests for owner=secret-uid query=private-text')

    def query(**kwargs):
        raise error

    scoped = adapter.OwnerIndex(SimpleNamespace(query=query), 'secret-uid', index_name='test-index')
    monkeypatch.setattr(scoped, '_route', lambda family: 'ns2-p1-secret-bucket')
    with pytest.raises(PineconeApiException) as caught:
        scoped.query(
            namespace='ns2',
            caller='query_memory_vector_candidates',
            filter={'uid': 'secret-uid'},
            top_k=10,
        )
    assert caught.value is error
    assert (
        sample(
            registry,
            'omi_pinecone_queries_total',
            family='ns2',
            route_mode='partitioned',
            caller='query_memory_vector_candidates',
        )
        == 1
    )
    assert (
        sample(
            registry,
            'omi_pinecone_query_errors_total',
            family='ns2',
            route_mode='partitioned',
            caller='query_memory_vector_candidates',
            status_class='429',
        )
        == 1
    )
    output = generate_latest(registry)
    assert b'secret-uid' not in output
    assert b'private-text' not in output
    assert b'secret-bucket' not in output


def test_owner_index_pre_provider_deadline_expiry_is_not_counted_as_provider_attempt(registry, monkeypatch):
    called = False

    def query(**kwargs):
        nonlocal called
        called = True
        return {}

    scoped = adapter.OwnerIndex(SimpleNamespace(query=query), 'synthetic-owner', index_name='test-index')
    monkeypatch.setattr(scoped, '_route', lambda family: family)
    with pytest.raises(TimeoutError):
        scoped.query(
            namespace='ns2',
            caller='query_memory_vector_candidates',
            filter={'uid': 'synthetic-owner'},
            deadline_monotonic=0.0,
        )
    assert not called
    assert (
        sample(
            registry,
            'omi_pinecone_queries_total',
            family='ns2',
            route_mode='legacy',
            caller='query_memory_vector_candidates',
        )
        is None
    )
    assert (
        sample(
            registry,
            'omi_pinecone_query_errors_total',
            family='ns2',
            route_mode='legacy',
            caller='query_memory_vector_candidates',
            status_class='timeout',
        )
        is None
    )


def test_broken_error_attribute_does_not_mask_provider_exception(registry, monkeypatch):
    class _BrokenStatusError(Exception):
        @property
        def status(self):
            raise RuntimeError('broken status getter')

    error = _BrokenStatusError('provider failed')
    scoped = adapter.OwnerIndex(
        SimpleNamespace(query=lambda **kwargs: (_ for _ in ()).throw(error)),
        'synthetic-owner',
        index_name='test-index',
    )
    monkeypatch.setattr(scoped, '_route', lambda family: family)
    with pytest.raises(_BrokenStatusError) as caught:
        scoped.query(namespace='ns1', caller='query_vectors', filter={'uid': 'synthetic-owner'})
    assert caught.value is error
    assert sample(registry, 'omi_pinecone_queries_total') == 1
    assert registry.get_sample_value('omi_pinecone_query_metering_errors_total') == 1


def test_exporter_failure_cannot_break_query(registry, monkeypatch):
    response = {'usage': {'read_units': 1}}
    scoped = adapter.OwnerIndex(SimpleNamespace(query=lambda **kwargs: response), 'synthetic-owner', index_name='test')
    monkeypatch.setattr(scoped, '_route', lambda family: family)

    def broken(*args, **kwargs):
        raise RuntimeError('meter unavailable')

    monkeypatch.setattr(metrics, 'record_query', broken)
    assert scoped.query(namespace='ns1', filter={'uid': 'synthetic-owner'}) is response
    assert registry.get_sample_value('omi_pinecone_query_metering_errors_total') == 1
    monkeypatch.setattr(metrics.METERING_ERRORS, 'inc', broken)
    assert scoped.query(namespace='ns1', filter={'uid': 'synthetic-owner'}) is response


def test_all_vector_db_query_calls_have_closed_explicit_callers():
    path = Path(__file__).resolve().parents[2] / 'database/vector_db.py'
    calls = []
    for function in ast.walk(ast.parse(path.read_text())):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for call in ast.walk(function):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == 'query':
                caller = next(keyword.value for keyword in call.keywords if keyword.arg == 'caller')
                assert isinstance(caller, ast.Constant) and caller.value == function.name
                assert caller.value in metrics.CALLERS
                calls.append(caller.value)
    assert len(calls) == 11


def test_cloud_run_profiles_admit_meter_counters():
    root = Path(__file__).resolve().parents[2]
    names = [
        'omi_pinecone_queries_total',
        'omi_pinecone_query_errors_total',
        'omi_pinecone_read_units_total',
        'omi_pinecone_query_missing_usage_total',
        'omi_pinecone_historical_keyword_searches_total',
        'omi_pinecone_query_metering_errors_total',
    ]
    profiles = (
        'cloud_run_gmp_sidecar.yaml',
        'cloud_run_gmp_sync.yaml',
        'cloud_run_gmp_backend_sync.yaml',
        'cloud_run_gmp_backend_integration.yaml',
    )
    for profile in profiles:
        config = yaml.safe_load((root / 'deploy' / profile).read_text())
        rules = effective_rules(config['spec']['endpoints'][0]['metricRelabeling'])
        for name in names:
            assert all(
                re.fullmatch(rule['regex'], name)
                for rule in rules
                if rule['action'] == 'keep' and rule['sourceLabels'] == ['__name__']
            ), (profile, name)
            assert not any(
                re.fullmatch(rule['regex'], name)
                for rule in rules
                if rule['action'] == 'drop' and rule['sourceLabels'] == ['__name__']
            ), (profile, name)
