"""The request budget of a memory search GET, and what the caller gets when it runs out."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator, Optional

from fastapi import HTTPException

from utils.other.list_budget import (
    ListReadBudget,
    ListReadBudgetExhausted,
    finish_list_budget,
    list_read_budget_for_request,
)

# REST dispatches through the same registry as MCP tools. Keep its deadline
# out of tool arguments and out of canonical read admission/retries.
mcp_keyword_budget: ContextVar[Optional[ListReadBudget]] = ContextVar("mcp_keyword_budget", default=None)


def require_complete_if_empty(rows: Any, budget: ListReadBudget) -> None:
    """No rows from a search that could not look everywhere is not the answer "nothing found"."""
    if not rows and budget.truncated:
        raise ListReadBudgetExhausted(budget.exhaustion_reason or 'deadline')


@contextmanager
def memory_search_budget(request: Any, response: Any, *, context: Any) -> Iterator[ListReadBudget]:
    """Run a developer memory search under the time left for its request.

    Partial results carry the truncated header; time running out without results is a 503.
    """
    budget = list_read_budget_for_request(request, route='historical-search', owner_uid=context.uid, context=context)
    token = mcp_keyword_budget.set(budget)
    try:
        yield budget
    except ListReadBudgetExhausted:
        budget.mark_partial()
        raise HTTPException(
            status_code=503,
            detail='Memory search temporarily unavailable. Try again shortly.',
            headers={'Retry-After': '1'},
        ) from None
    finally:
        mcp_keyword_budget.reset(token)
        finish_list_budget(response, budget)
