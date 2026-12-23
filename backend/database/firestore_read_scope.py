"""Apply one route's read budget at the synchronous Firestore SDK boundary."""

from contextvars import ContextVar
from functools import wraps
from inspect import signature
from typing import Any, Callable, Iterator

from google.api_core.exceptions import DeadlineExceeded

from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted

request_read_budget: ContextVar[ListReadBudget | None] = ContextVar('request_read_budget', default=None)


def budget_firestore_rpc(
    original: Callable[..., Any], *, stream: bool = False, batch: bool = False
) -> Callable[..., Any]:
    """Used by the SDK read probe so nested readers share the same deadline."""
    parameters = signature(original)

    @wraps(original)
    def read(instance: Any, *args: Any, **kwargs: Any) -> Any:
        budget = request_read_budget.get()
        if budget is None:
            return original(instance, *args, **kwargs)

        call = parameters.bind(instance, *args, **kwargs)
        timeout = budget.rpc_timeout()
        previous_timeout = call.arguments.get('timeout')
        if isinstance(previous_timeout, (int, float)):
            timeout = min(timeout, previous_timeout)
        call.arguments.update(timeout=timeout, retry=FIRESTORE_NO_RETRY)
        if stream and not batch and budget.require_bounded_queries:
            # Never let a nested query fetch beyond the allowance or silently
            # shorten an authoritative result (e.g. a visibility check).
            limit = getattr(instance, '_limit', None)
            if limit is None or limit > budget.remaining_documents:
                budget.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
        if batch:
            refs = list(call.arguments['references'])
            if len(refs) > budget.remaining_documents:
                budget.mark_exhausted('documents')
                raise ListReadBudgetExhausted('documents')
            call.arguments['references'] = refs
        try:
            result = original(*call.args, **call.kwargs)
        except DeadlineExceeded as exc:
            budget.mark_exhausted('deadline')
            raise ListReadBudgetExhausted('deadline') from exc
        if stream:
            return _charge_stream(result, budget)
        budget.charge()
        return result

    return read


def _charge_stream(result: Any, budget: ListReadBudget) -> Iterator[Any]:
    count = 0
    try:
        for row in result:
            count += 1
            budget.charge()
            yield row
        if count == 0:
            budget.charge()  # An empty query still took one read.
    except DeadlineExceeded as exc:
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    finally:
        close = getattr(result, 'close', None)
        if close is not None:
            close()
