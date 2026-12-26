"""Unit tests for TimeoutMiddleware stale request check (#5929).

Verifies:
- Clock skew tolerance: requests within max_age + skew_allowance pass
- Truly stale requests (beyond tolerance) are rejected with 408
- Malformed headers are ignored (request proceeds)
- Future-dated headers are not rejected
- Clock skew allowance is configurable via env var
- Timeout path returns 504
"""

import asyncio
import json
import os
import time
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from config.request_clock import started_at
from utils.other.timeout import TimeoutMiddleware


def _make_app(methods_timeout=None):
    """Create a minimal Starlette app with TimeoutMiddleware."""

    async def ok_endpoint(request):
        return PlainTextResponse("ok")

    async def slow_endpoint(request):
        await asyncio.Event().wait()
        return PlainTextResponse("slow")

    app = Starlette(
        routes=[
            Route("/ok", ok_endpoint, methods=["GET", "POST"]),
            Route("/slow", slow_endpoint, methods=["GET"]),
        ],
    )
    app.add_middleware(TimeoutMiddleware, methods_timeout=methods_timeout or {})
    return app


def _make_request(method: str = "GET", path: str = "/slow") -> Request:
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 50000),
            "query_string": b"",
        }
    )


async def _never_returns(request):
    await asyncio.Event().wait()
    return PlainTextResponse("slow")


def test_fresh_request_passes():
    """Request with fresh timestamp passes through."""
    app = _make_app()
    client = TestClient(app)
    fresh_time = str(time.time())
    response = client.get("/ok", headers={"X-Request-Start-Time": fresh_time})
    assert response.status_code == 200


def test_within_clock_skew_tolerance_passes():
    """Request from phone with ~5min clock skew passes (within tolerance).

    Default: max_age=5min, skew_allowance=5min, effective threshold=10min.
    A 7-minute-old request should pass.
    """
    app = _make_app()
    client = TestClient(app)
    # 7 minutes ago — beyond max_age (5min) but within max_age + skew_allowance (10min)
    skewed_time = str(time.time() - 420)
    response = client.get("/ok", headers={"X-Request-Start-Time": skewed_time})
    assert response.status_code == 200


def test_beyond_tolerance_rejected_with_clock_skew_json():
    """Request beyond max_age + skew_allowance returns 408 with clock skew JSON.

    Default: max_age=5min, skew_allowance=5min, effective threshold=10min.
    A 15-minute-old request should be rejected with diagnostic info.
    """
    app = _make_app()
    client = TestClient(app)
    very_stale_time = str(time.time() - 900)  # 15 minutes ago
    response = client.get("/ok", headers={"X-Request-Start-Time": very_stale_time})
    assert response.status_code == 408
    body = response.json()
    assert body["error"] == "clock_skew"
    assert "server_time" in body
    assert "client_time" in body
    assert "skew_seconds" in body
    assert body["skew_seconds"] >= 900
    assert "hint" in body


def test_at_threshold_minus_1s_passes():
    """Request 1s under threshold passes (strict > comparison)."""
    app = _make_app()
    client = TestClient(app)
    # Default threshold: 5*60 + 5*60 = 600s. 599s should pass (under threshold).
    near_time = str(time.time() - 599)
    response = client.get("/ok", headers={"X-Request-Start-Time": near_time})
    assert response.status_code == 200


def test_just_beyond_boundary_rejected():
    """Request 1s beyond threshold is rejected."""
    app = _make_app()
    client = TestClient(app)
    # Default threshold: 600s. Set to 601s ago — just beyond.
    boundary_time = str(time.time() - 601)
    response = client.get("/ok", headers={"X-Request-Start-Time": boundary_time})
    assert response.status_code == 408


def test_just_within_boundary_passes():
    """Request just within max_age + skew_allowance passes."""
    app = _make_app()
    client = TestClient(app)
    # Default threshold: 600s. Set to 590s ago (10s margin).
    within_time = str(time.time() - 590)
    response = client.get("/ok", headers={"X-Request-Start-Time": within_time})
    assert response.status_code == 200


def test_multipart_upload_with_skew_passes():
    """Multipart file upload with clock skew within tolerance passes (#5929)."""
    app = _make_app()
    client = TestClient(app)
    # 7 minutes ago — simulates phone clock 5min behind + 2min transfer
    skewed_time = str(time.time() - 420)
    response = client.post(
        "/ok",
        files={"file": ("test.wav", b"fake audio data", "audio/wav")},
        headers={"X-Request-Start-Time": skewed_time},
    )
    assert response.status_code == 200


def test_malformed_header_passes():
    """Malformed X-Request-Start-Time header is ignored, request proceeds."""
    app = _make_app()
    client = TestClient(app)
    response = client.get("/ok", headers={"X-Request-Start-Time": "not-a-number"})
    assert response.status_code == 200


def test_no_header_passes():
    """Request without X-Request-Start-Time header proceeds normally."""
    app = _make_app()
    client = TestClient(app)
    response = client.get("/ok")
    assert response.status_code == 200


def test_future_dated_header_passes():
    """Future-dated X-Request-Start-Time (client clock ahead) should not 408."""
    app = _make_app()
    client = TestClient(app)
    future_time = str(time.time() + 600)  # 10 minutes in future
    response = client.get("/ok", headers={"X-Request-Start-Time": future_time})
    assert response.status_code == 200


def test_custom_skew_allowance_via_env(monkeypatch):
    """HTTP_CLOCK_SKEW_ALLOWANCE env var controls clock skew tolerance."""
    monkeypatch.setenv("HTTP_CLOCK_SKEW_ALLOWANCE", "60")  # only 1 min allowance
    app = _make_app()
    client = TestClient(app)
    # 7 minutes ago — beyond max_age(5min) + skew(1min) = 6min threshold
    skewed_time = str(time.time() - 420)
    response = client.get("/ok", headers={"X-Request-Start-Time": skewed_time})
    assert response.status_code == 408


def test_zero_skew_allowance_original_behavior(monkeypatch):
    """With zero skew allowance, behavior matches original (max_age only)."""
    monkeypatch.setenv("HTTP_CLOCK_SKEW_ALLOWANCE", "0")
    app = _make_app()
    client = TestClient(app)
    # 6 minutes ago — beyond max_age(5min) + skew(0) = 5min threshold
    stale_time = str(time.time() - 360)
    response = client.get("/ok", headers={"X-Request-Start-Time": stale_time})
    assert response.status_code == 408


@pytest.mark.asyncio
async def test_timeout_returns_504():
    """Request exceeding timeout returns 504."""
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={"GET": 0.001})
    response = await middleware.dispatch(_make_request(), _never_returns)
    assert response.status_code == 504


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'method, path, configured, expected',
    [
        ('GET', '/v2/sync-local-files/held-audio/seg-1/audio', 30, 90),
        ('GET', '/v2/sync-local-files/held-audio/seg-2/audio', 120, 120),
        ('GET', '/v2/sync-local-files/held-audio', 30, 30),
        ('GET', '/v2/sync-local-files/held-audio/a/b/audio', 30, 30),
        ('GET', '/v2/sync-local-files/held-audio/seg-1/audio/extra', 30, 30),
        ('POST', '/v2/sync-local-files/held-audio/seg-1/audio', 15, 15),
        ('POST', '/v2/sync-local-files/held-audio/commit', 15, 15),
    ],
)
async def test_held_audio_download_timeout_scope(method, path, configured, expected):
    async def immediate(request):
        return Response()

    middleware = TimeoutMiddleware(Starlette(), methods_timeout={method: configured})
    with patch.object(asyncio, 'wait_for', wraps=asyncio.wait_for) as wait_for:
        await middleware.dispatch(_make_request(method=method, path=path), immediate)
    assert wait_for.await_args.kwargs['timeout'] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('elapsed, status', [(75, 200), (91, 504)])
async def test_held_audio_waits_for_preparation_within_deadline(monkeypatch, elapsed, status):
    loop = asyncio.get_running_loop()
    clock = loop.time
    request = _make_request(path='/v2/sync-local-files/held-audio/seg-1/audio')
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={'GET': 30})

    async def prepare_wav(request):
        # Advance the event loop past the former cutoff and let due timers run.
        monkeypatch.setattr(loop, 'time', lambda: clock() + elapsed)
        await asyncio.sleep(0.001)
        return Response(b'RIFFdata', media_type='audio/wav')

    response = await middleware.dispatch(request, prepare_wav)
    assert response.status_code == status
    assert response.body == (b'RIFFdata' if status == 200 else b'')
    assert request.state.omi_request_deadline_monotonic - request.state.omi_request_started_monotonic == pytest.approx(
        90
    )


@pytest.mark.asyncio
async def test_post_timeout_override():
    """POST requests use HTTP_POST_TIMEOUT when set (#5941)."""
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={"POST": 0.001})
    response = await middleware.dispatch(_make_request(method="POST", path="/upload"), _never_returns)
    assert response.status_code == 504


@pytest.mark.asyncio
async def test_post_timeout_none_falls_back_to_default(monkeypatch):
    """POST with None timeout falls back to HTTP_DEFAULT_TIMEOUT (#5941)."""
    monkeypatch.setenv("HTTP_DEFAULT_TIMEOUT", "0.001")
    # POST: None mirrors main.py when HTTP_POST_TIMEOUT env var is unset.
    # _parse_methods_timeout skips None and falls back to HTTP_DEFAULT_TIMEOUT.
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={"POST": None})
    response = await middleware.dispatch(_make_request(method="POST", path="/upload"), _never_returns)
    assert response.status_code == 504


def test_main_methods_timeout_includes_post():
    """backend/main.py methods_timeout dict includes POST wired to HTTP_POST_TIMEOUT (#5941).

    AST-parses main.py to verify the POST entry exists in the methods_timeout
    assignment and is wired to os.environ.get('HTTP_POST_TIMEOUT'), without
    importing the full app (avoids startup side effects).
    """
    import ast
    from pathlib import Path

    main_py = Path(__file__).resolve().parents[2] / "main.py"
    tree = ast.parse(main_py.read_text(encoding="utf-8"), filename=str(main_py))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "methods_timeout":
                    assert isinstance(node.value, ast.Dict)
                    key_value_pairs = dict(zip(node.value.keys, node.value.values))
                    post_key = None
                    post_value = None
                    for k, v in zip(node.value.keys, node.value.values):
                        if isinstance(k, ast.Constant) and k.value == "POST":
                            post_key = k
                            post_value = v
                            break
                    assert post_key is not None, "POST missing from methods_timeout keys"
                    # Verify value is os.environ.get('HTTP_POST_TIMEOUT')
                    assert isinstance(post_value, ast.Call), "POST value should be a function call"
                    assert isinstance(post_value.args[0], ast.Constant), "First arg should be a string constant"
                    assert (
                        post_value.args[0].value == "HTTP_POST_TIMEOUT"
                    ), f"POST env var should be HTTP_POST_TIMEOUT, got {post_value.args[0].value}"
                    return
    raise AssertionError("methods_timeout assignment not found in main.py")


@pytest.mark.asyncio
@pytest.mark.parametrize('path', ['/v2/dream-agent/sweep', '/v2/dream-agent/canary', '/v1/dream/runs', '/other'])
async def test_dream_v2_outer_timeout_is_dynamic_and_path_scoped(monkeypatch, path):
    seen = []
    real_wait_for = asyncio.wait_for

    async def capture(awaitable, timeout):
        seen.append(timeout)
        return await real_wait_for(awaitable, timeout)

    async def immediate(request):
        return PlainTextResponse('ok')

    monkeypatch.setattr(asyncio, 'wait_for', capture)
    middleware = TimeoutMiddleware(Starlette(), paths_timeout={path: 90})
    request = _make_request(method='POST', path=path)
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'false')
    await middleware.dispatch(request, immediate)
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'true')
    await middleware.dispatch(request, immediate)
    monkeypatch.setenv('DREAM_AGENT_ENABLED', 'false')
    await middleware.dispatch(request, immediate)
    assert seen == [90, 90 if path == '/other' else 1710, 90]


@pytest.mark.asyncio
async def test_original_upload_arrival_clock_is_server_owned_and_reset():
    middleware = TimeoutMiddleware(Starlette())
    seen = []

    async def handler(request):
        clock = started_at.get()
        assert isinstance(clock, float) and clock <= time.time()
        seen.append(clock)
        await asyncio.sleep(0)
        assert started_at.get() == clock
        return Response(status_code=202)

    assert started_at.get() is None
    responses = await asyncio.gather(*(middleware.dispatch(_make_request(method="POST"), handler) for _ in range(2)))
    assert [response.status_code for response in responses] == [202, 202]
    assert len(seen) == 2 and started_at.get() is None


@pytest.mark.asyncio
async def test_original_upload_arrival_clock_resets_on_timeout():
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={"GET": 0.001})
    response = await middleware.dispatch(_make_request(), _never_returns)
    assert response.status_code == 504 and started_at.get() is None


@pytest.mark.asyncio
@pytest.mark.parametrize('service', ['backend-sync', 'backend'])
async def test_sync_timeout_records_trace_and_executor_pressure(monkeypatch, capsys, service):
    from utils.other import timeout as timeout_module

    monkeypatch.setenv('K_SERVICE', service)
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'test-project')
    monkeypatch.setattr(
        timeout_module,
        'get_executor_metrics',
        lambda: [{'name': 'db', 'active_count': 32, 'max_workers': 32, 'queue_depth': 5}],
    )
    trace_id = b'123456789012345678901234567890ab'
    request = _make_request(path='/item/private-id')
    request.scope['route'] = Route('/item/{item_id}', _never_returns)
    request.scope['headers'] = [(b'x-cloud-trace-context', trace_id + b'/1;o=0')]
    middleware = TimeoutMiddleware(Starlette(), methods_timeout={'GET': 0.001})

    response = await middleware.dispatch(request, _never_returns)

    assert response.status_code == 504
    stdout = capsys.readouterr().out
    if service != 'backend-sync':
        assert stdout == ''
        return
    assert 'private-id' not in stdout
    event = json.loads(stdout)
    assert event['route'] == '/item/{item_id}'
    assert event['message'] == 'backend_sync_http_timeout'
    assert event['executors'] == {'db': {'active': 32, 'workers': 32, 'queued': 5}}
    assert event['logging.googleapis.com/trace'] == f'projects/test-project/traces/{trace_id.decode()}'
    assert event['logging.googleapis.com/spanId'] == '0000000000000001'
    assert event['logging.googleapis.com/trace_sampled'] is False


@pytest.mark.asyncio
async def test_sync_long_request_records_pressure_before_application_timeout(monkeypatch, capsys):
    from utils.other import timeout as timeout_module

    monkeypatch.setenv('K_SERVICE', 'backend-sync')
    monkeypatch.setattr(timeout_module, 'SYNC_DEADLINE_WARNING_SECONDS', 0)
    snapshot_taken = asyncio.Event()

    def get_metrics():
        snapshot_taken.set()
        return [{'name': 'db', 'active_count': 1, 'max_workers': 1, 'queue_depth': 2}]

    async def handler(request):
        await snapshot_taken.wait()
        return PlainTextResponse('ok')

    monkeypatch.setattr(timeout_module, 'get_executor_metrics', get_metrics)
    path = '/v1/conversation-finalization-jobs/run'
    middleware = TimeoutMiddleware(Starlette(), paths_timeout={path: 1500})
    request = _make_request(method='POST', path=path)
    request.scope['route'] = Route(path, handler, methods=['POST'])

    response = await asyncio.wait_for(middleware.dispatch(request, handler), timeout=1)

    assert response.status_code == 200
    event = json.loads(capsys.readouterr().out)
    assert event['message'] == 'backend_sync_http_approaching_cloud_run_deadline'
    assert event['route'] == path
    assert event['timeout_seconds'] == 1500
    assert event['executors'] == {'db': {'active': 1, 'workers': 1, 'queued': 2}}
