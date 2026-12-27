import json
from unittest.mock import AsyncMock, Mock

import pytest

from utils.observability import recovery_metrics


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'kind, result, expected',
    [
        ('partial_erasure', 'erased', 'done'),
        ('partial_erasure', 'no_tombstone', 'done'),
        ('partial_erasure', 'held', 'held'),
        ('partial_erasure', 'busy', 'retry'),
        ('partial_erasure', 'expired_transaction', 'retry'),
        ('partial_erasure', Exception('transient'), 'retry'),
        ('partial_erasure', 'missing', None),
        ('partial_erasure', 'superseded', None),
        ('partial_erasure', 'in_progress', None),
        ('erasure', 'erased', None),
        ('batch_purge', Exception('transient'), None),
    ],
)
async def test_only_partial_erasure_attempts_are_counted(monkeypatch, kind, result, expected):
    from routers import users

    observed = []
    for name in ('done', 'held', 'retry'):
        monkeypatch.setattr(recovery_metrics._PARTIAL.labels(name), 'inc', lambda label=name: observed.append(label))
    request = Mock(json=AsyncMock(return_value={'kind': kind, 'job_id': 'job', 'generation': 1}))
    failed = isinstance(result, Exception)
    worker = Mock(side_effect=result if failed else None, return_value=result)
    monkeypatch.setattr(users.conversation_batch_purge_jobs, 'run_erasure_job', worker)
    monkeypatch.setattr(users.batch_pipeline_conversation_purge_scans, 'run_job', worker)

    async def execute(executor, operation, *args):
        return operation(*args)

    monkeypatch.setattr(users, 'run_blocking', execute)
    response = await users.run_conversation_batch_purge(request, retry_count=0)
    assert response.status_code == (500 if failed else 200)
    assert json.loads(response.body) == ({'status': 'retry'} if failed else {'status': 'done', 'outcome': result})
    if kind == 'partial_erasure':
        assert worker.call_args.kwargs['collection'] == users.conversation_batch_purge_jobs.PARTIAL_ERASURE_COLLECTION
    assert observed == ([expected] if expected else [])


def test_failed_metric_is_best_effort(monkeypatch):
    monkeypatch.setattr(recovery_metrics._HELD, 'inc', Mock(side_effect=ValueError))
    recovery_metrics.record_partial_erasure('held')
