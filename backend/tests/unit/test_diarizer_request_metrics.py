"""Request metrics for the live embedding service and the final-pass demand counter."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

SERVICE_ROOT = Path(__file__).resolve().parents[2] / 'diarizer'


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT))
    return (
        importlib.import_module('request_metrics'),
        importlib.import_module('api_v2'),
        importlib.import_module('admission'),
    )


def sample(name: str, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_routes_export_at_zero_before_traffic(modules):
    request_metrics, _, _ = modules
    for route in request_metrics.ROUTES:
        assert REGISTRY.get_sample_value('omi_diarizer_inflight_requests', {'route': route}) is not None
        assert REGISTRY.get_sample_value('omi_diarizer_requests_total', {'route': route, 'code': '2xx'}) is not None


def test_middleware_counts_status_class_latency_and_inflight(modules):
    request_metrics, _, _ = modules
    app = FastAPI()
    app.add_middleware(request_metrics.RequestMetricsMiddleware)
    seen_inflight = []

    @app.post('/v2/embedding')
    def embed(request: Request):
        seen_inflight.append(sample('omi_diarizer_inflight_requests', route='/v2/embedding'))
        if request.query_params.get('fail'):
            raise HTTPException(400, 'bad audio')
        return [1.0]

    @app.get('/health')
    def health():
        return {'status': 'healthy'}

    ok_before = sample('omi_diarizer_requests_total', route='/v2/embedding', code='2xx')
    bad_before = sample('omi_diarizer_requests_total', route='/v2/embedding', code='4xx')
    count_before = sample('omi_diarizer_request_duration_seconds_count', route='/v2/embedding')
    with TestClient(app) as client:
        assert client.post('/v2/embedding').status_code == 200
        assert client.post('/v2/embedding?fail=1').status_code == 400
        assert client.get('/health').status_code == 200

    assert seen_inflight and all(value >= 1 for value in seen_inflight)
    assert sample('omi_diarizer_inflight_requests', route='/v2/embedding') == 0
    assert sample('omi_diarizer_requests_total', route='/v2/embedding', code='2xx') == ok_before + 1
    assert sample('omi_diarizer_requests_total', route='/v2/embedding', code='4xx') == bad_before + 1
    assert sample('omi_diarizer_request_duration_seconds_count', route='/v2/embedding') == count_before + 2
    assert REGISTRY.get_sample_value('omi_diarizer_requests_total', {'route': '/health', 'code': '2xx'}) is None


def test_unhandled_error_counts_as_5xx_and_releases_inflight(modules):
    request_metrics, _, _ = modules
    app = FastAPI()
    app.add_middleware(request_metrics.RequestMetricsMiddleware)

    @app.post('/v1/embedding')
    def explode():
        raise RuntimeError('synthetic')

    before = sample('omi_diarizer_requests_total', route='/v1/embedding', code='5xx')
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post('/v1/embedding').status_code == 500
    assert sample('omi_diarizer_requests_total', route='/v1/embedding', code='5xx') == before + 1
    assert sample('omi_diarizer_inflight_requests', route='/v1/embedding') == 0


def test_final_pass_counts_offered_audio_for_admitted_and_refused(modules):
    _, api, admission = modules
    queue = admission.AdmissionQueue(capacity=1)
    app = FastAPI()
    app.include_router(api.create_router(lambda *_args: {'turns': []}, queue))
    admitted = sample('omi_diarization_v2_offered_audio_seconds_total', outcome='admitted')
    rejected = sample('omi_diarization_v2_offered_audio_seconds_total', outcome='rejected')
    pcm = b'\0' * 64000  # two audio seconds of 16 kHz s16le
    try:
        with TestClient(app) as client:
            with queue.admit():
                response = client.post('/v2/diarization', content=pcm, headers={'content-type': 'audio/pcm'})
                assert response.status_code == 429
            response = client.post('/v2/diarization', content=pcm, headers={'content-type': 'audio/pcm'})
            assert response.status_code == 200
    finally:
        queue.executor.shutdown()
    assert sample('omi_diarization_v2_offered_audio_seconds_total', outcome='rejected') == pytest.approx(rejected + 2)
    assert sample('omi_diarization_v2_offered_audio_seconds_total', outcome='admitted') == pytest.approx(admitted + 2)


def test_offer_without_content_length_is_counted_unsized(modules):
    _, api, _ = modules

    class Headers(dict):
        pass

    class Fake:
        headers = Headers({'content-length': 'nope'})

    before = sample('omi_diarization_v2_offered_unsized_total', outcome='rejected')
    api.record_offer(Fake(), 'rejected')
    assert sample('omi_diarization_v2_offered_unsized_total', outcome='rejected') == before + 1
    assert api.offered_seconds(type('R', (), {'headers': {}})()) is None


@pytest.mark.parametrize('entrypoint', ['main', 'batch_main'])
def test_both_apps_install_the_middleware(entrypoint):
    source = (SERVICE_ROOT / f'{entrypoint}.py').read_text(encoding='utf-8')
    assert 'app.add_middleware(RequestMetricsMiddleware)' in source
