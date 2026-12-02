"""Carry one scheduling claim through the canonical projector and its executors."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar

from database.batch_pipeline_projection_outbox import Obligation, holds_claim
from database.batch_pipeline_projection_protocol import ProjectionBlocked

_delivery_claim: ContextVar[tuple[Obligation, str, Callable[[], float]] | None] = ContextVar(
    'projection_delivery_claim', default=None
)


@contextmanager
def fenced_delivery(key: Obligation, token: str, clock: Callable[[], float]):
    previous = _delivery_claim.set((key, token, clock))
    try:
        yield
    finally:
        _delivery_claim.reset(previous)


def assert_delivery_claim(segment_id: str, row: dict | Callable[[], dict]) -> None:
    delivery = _delivery_claim.get()
    if delivery is not None:
        key, token, clock = delivery
        if key.segment_id == segment_id:
            entry = row() if callable(row) else row
            if not holds_claim(entry, key, token, clock()):
                raise ProjectionBlocked('projection delivery claim lost')


def publish_client_completion(binding, result: dict) -> None:
    """A current Redis lease publishes only the already durable ledger result.

    Missing Redis jobs are recovered by intake/WAL from the content ledger;
    they must never make an accepted job eligible for legacy compute again.
    """
    from database.sync_jobs import (
        get_sync_job,
        try_acquire_sync_job_run_lock,
        release_job_run_lock,
        fenced_finalize_sync_job_from_durable_ledger,
    )

    if binding.native_record:
        return
    job = get_sync_job(binding.job_id)
    if job is None:
        return
    if job.get('uid') != binding.owner_id or job.get('content_id') != binding.content_id:
        raise ProjectionBlocked('client job binding mismatch')
    if job.get('status') == 'completed' and job.get('result') == result:
        return
    token = try_acquire_sync_job_run_lock(binding.job_id)
    if token is None:
        raise ProjectionBlocked('client job publication lease busy')
    try:
        mutation = fenced_finalize_sync_job_from_durable_ledger(binding.job_id, token, result)
        if not mutation.applied:
            raise ProjectionBlocked('client job publication fenced')
    finally:
        release_job_run_lock(binding.job_id, token)
