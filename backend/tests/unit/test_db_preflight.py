"""SCA-9169: a starved DB pool must not consume the HTTP request lifetime."""

import asyncio
import threading
from unittest.mock import Mock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from routers import batch_pipeline, batch_provider_stt, enrichment, mcp_sse
from utils import db_preflight
from utils.enrichment import age_gate, outbox
from utils.executors import MonitoredThreadPoolExecutor, run_blocking
from utils.mcp_server import transport


@pytest.mark.asyncio
async def test_worker_timeout_and_caller_cancellation_are_not_preflight_expiry():
    with pytest.raises(TimeoutError, match='dependency timeout'):
        async with db_preflight.db_preflight_budget():
            raise TimeoutError('dependency timeout')
    with pytest.raises(asyncio.CancelledError):
        async with db_preflight.db_preflight_budget():
            raise asyncio.CancelledError


@pytest.mark.asyncio
async def test_starved_db_retries_before_claim_or_dispatch_then_recovers(monkeypatch, caplog):
    app = FastAPI()
    for module in (batch_pipeline, batch_provider_stt, enrichment, mcp_sse):
        app.include_router(module.router)
    for dependency in (
        batch_pipeline.verify_worker,
        batch_provider_stt.verify_provider_stt_task,
        enrichment.verify_enrichment_task,
    ):
        app.dependency_overrides[dependency] = lambda: 0
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('MCP_AUTH_EXECUTOR', 'db')  # Exercise the shared-pool rollback.
    service = Mock()
    monkeypatch.setattr(batch_pipeline, 'serving_for_stage', lambda stage: service)
    monkeypatch.setattr(outbox, 'owns_runtime', lambda: True)
    monkeypatch.setattr(age_gate, 'max_age_seconds', lambda: 1)
    park = Mock(return_value=True)
    monkeypatch.setattr(age_gate, 'park_if_expired', park)
    lookup = Mock()
    monkeypatch.setattr(batch_provider_stt, 'outbox_for', lookup)
    authenticate = Mock(return_value=None)
    monkeypatch.setattr(transport, 'authenticate_mcp_request', authenticate)
    monkeypatch.setattr(transport, 'schedule_mcp_active', Mock())
    monkeypatch.setattr(transport, 'log_mcp_request', Mock())

    deliveries = {
        '/v2/enrichment/run': {'kind': 'enrichment', 'key': 'a' * 64, 'task_token': 'b' * 32},
        batch_provider_stt.ROUTE: {'kind': 'provider_stt', 'row_id': 'unit', 'wake_token': 'wake'},
        '/v2/batch-pipeline/recover-quarantine': {'stage': 'dev', 'segment_id': 'unit'},
    }
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()

    def stall():
        loop.call_soon_threadsafe(started.set)
        return release.wait(5)

    with MonitoredThreadPoolExecutor('test_preflight', max_workers=1, thread_name_prefix='db') as pool:
        for module in (db_preflight, enrichment, batch_pipeline, batch_provider_stt, transport):
            monkeypatch.setattr(module, 'db_executor', pool)
        monkeypatch.setattr(db_preflight, '_next_sample', 0)
        stalled = pool.submit(stall)
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            assert db_preflight.DB_PREFLIGHT_SECONDS == 10
            # Expire on the next loop turn. No wall-clock assertions or sleeps.
            monkeypatch.setattr(db_preflight, 'DB_PREFLIGHT_SECONDS', 0)
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
                for path, body in deliveries.items():
                    response = await client.post(path, json=body)
                    assert response.status_code == 409, response.text
                    assert response.json() == {'status': 'retry', 'reason': 'dependency_warming'}
                for path in ('/v1/mcp', '/v1/mcp/sse'):
                    response = await client.post(path, headers={'Authorization': 'Bearer synthetic-secret'}, json={})
                    assert response.status_code == 503
                    assert int(response.headers['retry-after']) > 0
        finally:
            release.set()
        assert stalled.result()
        monkeypatch.setattr(db_preflight, 'DB_PREFLIGHT_SECONDS', 10)
        async with db_preflight.db_preflight_budget():
            assert await run_blocking(pool, str, 42) == '42'
    # The subsequent success also proves the queue has drained.
    park.assert_not_called()
    service.store.run.assert_not_called()
    lookup.assert_not_called()
    authenticate.assert_not_called()
    assert caplog.text.count('event=db_preflight_expired') == 1
    assert 'threading.py:' in caplog.text
    assert 'synthetic-secret' not in caplog.text
