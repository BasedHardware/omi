"""Deadline and provider reads for the subscription and plan-catalog GETs."""

import asyncio
import os
from typing import Any, Awaitable, Callable, ParamSpec, TypeVar

import stripe
from fastapi import HTTPException, Request

from database.firestore_read_scope import request_read_budget
from database.redis_db import bounded_redis
from utils.executors import db_executor, run_blocking, stripe_executor
from utils.observability.fallback import record_fallback
from utils.other.list_budget import (
    LIST_READ_DEFAULT_BUDGET_SECONDS,
    ListReadBudget,
    ListReadBudgetExhausted,
    resolve_list_read_budget_seconds,
)

T = TypeVar('T')
P = ParamSpec('P')


def billing_read_budget(request: Request, route: str) -> ListReadBudget:
    # Keep even an operator override inside the GET wall. The ordinary
    # production cutoff is 30 seconds and the shared read default is 24.
    get_wall = float(os.getenv('HTTP_GET_TIMEOUT') or os.getenv('HTTP_DEFAULT_TIMEOUT') or '120')
    seconds = min(resolve_list_read_budget_seconds(), LIST_READ_DEFAULT_BUDGET_SECONDS, max(0, get_wall - 1))
    return ListReadBudget.for_request(request, route=route, seconds=seconds, strict_documents=True)


async def run_billing_read(
    budget: ListReadBudget,
    read: Callable[[], Awaitable[T]],
    *,
    on_exhaustion: Callable[[], T] | None = None,
    fallback_mode: str = 'existing_prices',
) -> T:
    """Bound executor queueing and SDK/cache waits with the same deadline as RPCs."""
    deadline = asyncio.timeout(max(0, budget.remaining_seconds))

    token = request_read_budget.set(budget)
    try:
        budget.check()
        async with deadline:
            result = await read()
        budget.check()  # Some legacy optional readers catch upstream errors.
        return result
    except TimeoutError:
        if not deadline.expired():
            raise
        budget.mark_exhausted('deadline')
    except ListReadBudgetExhausted:
        pass
    except Exception:
        if not budget.truncated:
            raise
    finally:
        request_read_budget.reset(token)
    record_fallback(
        component='other',
        from_mode=budget.route,
        to_mode=fallback_mode if on_exhaustion else 'retryable_response',
        reason='timeout' if budget.exhaustion_reason == 'deadline' else 'quota',
        outcome='degraded' if on_exhaustion else 'exhausted',
    )
    if on_exhaustion is not None:
        return on_exhaustion()
    raise HTTPException(
        status_code=503,
        detail={'error': 'billing_read_budget_exhausted', 'retryable': True},
        headers={'Retry-After': '1'},
    )


async def read_billing_db(read: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    def read_on_worker() -> T:
        budget = request_read_budget.get()
        if budget is None:
            return read(*args, **kwargs)
        budget.check()
        with bounded_redis():
            return read(*args, **kwargs)

    return await run_blocking(db_executor, read_on_worker)


async def read_billing_stripe(read: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    def read_on_worker() -> T:
        budget = request_read_budget.get()
        if budget is not None:
            budget.check()
        return read(*args, **kwargs)

    return await run_blocking(stripe_executor, read_on_worker)


def _stripe_client(timeout: float, api_key: str) -> tuple[stripe.StripeClient, type[Exception]]:
    # Requests has separate connect/read waits. Share the remaining window
    # between them, and never retry a network request inside the route.
    http_client = stripe.RequestsClient(
        # Stripe 11.3 annotates an int but forwards the tuple directly to Requests.
        timeout=(timeout / 2, timeout / 2),  # pyright: ignore[reportArgumentType]
        proxy=stripe.proxy,
        verify_ssl_certs=stripe.verify_ssl_certs,
    )
    client = stripe.StripeClient(
        api_key,
        stripe_version=stripe.api_version,
        base_addresses={'api': stripe.api_base},
        max_network_retries=0,
        http_client=http_client,
    )
    # The pinned Stripe SDK chains the transport's exception as the cause.
    return client, http_client.requests.exceptions.Timeout


def recovery_stripe_client() -> stripe.StripeClient:
    """Bound background recovery GETs even outside a request read budget."""
    if not stripe.api_key:
        raise stripe.AuthenticationError('No Stripe API key configured')
    client, _ = _stripe_client(5.0, stripe.api_key)
    return client


def stripe_read(
    legacy: Callable[..., T],
    service: str,
    operation: str,
    *args: Any,
    api_key: str | None = None,
    max_timeout: float | None = None,
    **params: Any,
) -> T:
    """Use the installed Stripe configuration and bound only these GETs."""
    budget = request_read_budget.get()
    if budget is None:
        return legacy(*args, **params)
    timeout = budget.rpc_timeout()
    key = api_key or stripe.api_key
    if not key:
        raise stripe.AuthenticationError('No Stripe API key configured')
    client, timeout_error = _stripe_client(min(timeout, max_timeout or timeout), key)
    try:
        read = getattr(getattr(client, service), operation)
        result = read(*args, params=params or None)
    except stripe.APIConnectionError as exc:
        if isinstance(exc.__cause__, timeout_error) and (max_timeout is None or timeout <= max_timeout):
            budget.mark_exhausted('deadline')
            raise ListReadBudgetExhausted('deadline') from exc
        budget.check()
        raise
    budget.check()
    return result
