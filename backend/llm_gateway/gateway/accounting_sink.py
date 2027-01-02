"""Bounded, non-fatal persistence for gateway accounting events."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from database.llm_gateway_accounting import (
    GatewayAccountingAccountDeleted,
    halt_selfheal_pilot_cost_meter,
    record_llm_gateway_attempt,
)
from llm_gateway.gateway.accounting import (
    AccountingContext,
    AccountingEvent,
    AttemptTrace,
    ProviderAttempt,
    build_accounting_event,
)
from llm_gateway.gateway.metrics import observe_accounting_event
from utils.executors import db_executor, run_blocking

ACCOUNTING_ENABLED_ENV_VAR = 'LLM_GATEWAY_ACCOUNTING_ENABLED'
ACCOUNTING_WRITE_TIMEOUT_SECONDS_ENV_VAR = 'LLM_GATEWAY_ACCOUNTING_WRITE_TIMEOUT_SECONDS'
ACCOUNTING_MAX_PENDING_TRACES_ENV_VAR = 'LLM_GATEWAY_ACCOUNTING_MAX_PENDING_TRACES'
DEFAULT_ACCOUNTING_WRITE_TIMEOUT_SECONDS = 1.0
DEFAULT_ACCOUNTING_MAX_PENDING_TRACES = 1_000
_background_persistence_tasks: set[asyncio.Task[None]] = set()
_pilot_halt_tasks: set[asyncio.Task[None]] = set()
logger = logging.getLogger(__name__)


def schedule_attempt_trace(context: AccountingContext, trace: AttemptTrace) -> None:
    """Best-effort persist an immutable copy after the response has completed.

    Accounting must not add Firestore latency to model responses or streaming
    tails. Pending work is explicitly bounded: overflow is not silently lost,
    but observed as a dropped accounting event for alerting and reconciliation.
    """
    if not accounting_enabled() or not trace.attempts:
        if trace.attempts and context.selfheal_pilot_id:
            _schedule_pilot_halt(context, trace, 'gateway_accounting_disabled')
        return
    if len(_background_persistence_tasks) >= accounting_max_pending_traces():
        _observe_dropped_trace(context, trace)
        if context.selfheal_pilot_id:
            _schedule_pilot_halt(context, trace, 'gateway_accounting_queue_full')
        return
    snapshot = AttemptTrace(attempts=list(trace.attempts))
    task = asyncio.create_task(
        persist_attempt_trace(context, snapshot),
        name='llm-gateway-accounting-persistence',
    )
    _background_persistence_tasks.add(task)
    task.add_done_callback(_background_persistence_tasks.discard)


async def drain_accounting_persistence_tasks() -> None:
    """Give scheduled writes one configured timeout during orderly shutdown."""
    pending = tuple(_background_persistence_tasks)
    if pending:
        await asyncio.wait(pending, timeout=accounting_write_timeout_seconds())


async def persist_attempt_trace(context: AccountingContext, trace: AttemptTrace) -> None:
    """Persist all attempts in a trace concurrently without affecting serving.

    A timeout or Firestore failure is reflected in the bounded delivery metric,
    never converted into a user-facing model failure.
    """
    if not accounting_enabled():
        return
    await asyncio.gather(*(_persist_attempt(context, attempt, len(trace.attempts)) for attempt in trace.attempts))


def attempt_row(event: AccountingEvent, attempt: ProviderAttempt, count: int) -> dict[str, Any]:
    """Keep trace completeness and same-route Standard fallback on the existing memory write."""
    data = event.as_dict()
    if event.lane_id in {'omi:auto:memory-l1', 'omi:auto:memories', 'omi:auto:memory-l2'}:
        data.update(
            invocation_attempts=count,
            flex_fallback=attempt.flex_fallback,
            billable_usage_complete=event.billable_usage_complete,
        )
    return data


async def _persist_attempt(context: AccountingContext, attempt: ProviderAttempt, count: int) -> None:
    """Bound one write so retry/fallback attempts can flush concurrently."""
    event = None
    try:
        event = build_accounting_event(context, attempt)
        created = await asyncio.wait_for(
            run_blocking(
                db_executor, record_llm_gateway_attempt, attempt_row(event, attempt, count), fence_account_deletion=True
            ),
            timeout=accounting_write_timeout_seconds(),
        )
    except GatewayAccountingAccountDeleted:
        assert event is not None  # The persistence call raises this only after the event is built.
        observe_accounting_event(event, delivery='account_deleted')
        await _halt_pilot(event, 'gateway_accounting_account_deleted')
        return
    except Exception:
        if event is not None:
            observe_accounting_event(event, delivery='failed')
            await _halt_pilot(event, 'gateway_accounting_write_failed')
        else:
            logger.warning(
                'llm_gateway_accounting_event_build_failed provider=%s model=%s',
                attempt.provider,
                attempt.configured_model,
            )
        return
    observe_accounting_event(event, delivery='written' if created else 'duplicate')


def _observe_dropped_trace(context: AccountingContext, trace: AttemptTrace) -> None:
    """Expose bounded-queue overflow without storing a partial event."""
    for attempt in trace.attempts:
        try:
            event = build_accounting_event(context, attempt)
        except Exception:
            logger.warning(
                'llm_gateway_accounting_drop_observation_failed provider=%s model=%s',
                attempt.provider,
                attempt.configured_model,
            )
            continue
        observe_accounting_event(event, delivery='dropped')


def _schedule_pilot_halt(context: AccountingContext, trace: AttemptTrace, reason: str) -> None:
    """Persist a bounded fail-closed marker when a pilot event cannot be queued."""
    if _pilot_halt_tasks:
        return
    try:
        event = build_accounting_event(context, trace.attempts[0])
    except Exception:
        return
    task = asyncio.create_task(_halt_pilot(event, reason), name='llm-gateway-pilot-accounting-halt')
    _pilot_halt_tasks.add(task)
    _background_persistence_tasks.add(task)

    def discard(completed: asyncio.Task[None]) -> None:
        _pilot_halt_tasks.discard(completed)
        _background_persistence_tasks.discard(completed)

    task.add_done_callback(discard)


async def _halt_pilot(event, reason: str) -> None:
    if not event.selfheal_pilot_id:
        return
    try:
        await asyncio.wait_for(
            run_blocking(db_executor, halt_selfheal_pilot_cost_meter, event.as_dict(), reason),
            timeout=accounting_write_timeout_seconds(),
        )
    except Exception:
        logger.critical('selfheal pilot cost meter could not be halted reason=%s', reason)


def accounting_enabled() -> bool:
    return os.getenv(ACCOUNTING_ENABLED_ENV_VAR, '').strip().lower() in {'1', 'true', 'yes'}


def accounting_write_timeout_seconds() -> float:
    raw = os.getenv(ACCOUNTING_WRITE_TIMEOUT_SECONDS_ENV_VAR, '').strip()
    if not raw:
        return DEFAULT_ACCOUNTING_WRITE_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_ACCOUNTING_WRITE_TIMEOUT_SECONDS
    return value if value > 0 else DEFAULT_ACCOUNTING_WRITE_TIMEOUT_SECONDS


def accounting_max_pending_traces() -> int:
    raw = os.getenv(ACCOUNTING_MAX_PENDING_TRACES_ENV_VAR, '').strip()
    if not raw:
        return DEFAULT_ACCOUNTING_MAX_PENDING_TRACES
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_ACCOUNTING_MAX_PENDING_TRACES
    return value if value > 0 else DEFAULT_ACCOUNTING_MAX_PENDING_TRACES
