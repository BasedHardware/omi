"""Bounded transaction labels shared by serving pulls."""

from contextlib import contextmanager
from contextvars import ContextVar

from config.batch_pipeline import SCHEDULER_SHARDS

_pull_operation = ContextVar('batch_pull_operation', default='batch_pipeline_store')


def current_operation() -> str:
    return _pull_operation.get()


@contextmanager
def pull_operation(operation: str, shard: str):
    if operation not in {'claim', 'pull'} or shard not in {f'scheduler_{n:02d}' for n in range(SCHEDULER_SHARDS)}:
        raise ValueError('static pull operation and scheduler shard required')
    token = _pull_operation.set(f'batch_{operation} shard={shard}')
    try:
        yield
    finally:
        _pull_operation.reset(token)
