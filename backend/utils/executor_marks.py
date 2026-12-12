"""Markers ``utils.executors`` reads from submitted callables (SCA-3508).

Dependency-free so a caller can mark a task without importing the executor
module (which test harnesses often replace).
"""

# LIFECYCLE: permanent

from typing import Callable, TypeVar

F = TypeVar('F', bound=Callable[..., object])

NO_PROVIDER_CALL_ATTR = '_omi_no_provider_call'


def no_provider_call(fn: F) -> F:
    """Declare a fire-and-forget task that makes no provider or model call.

    For exports such as task-integration sync and user webhooks. Submitted from a
    privacy pre-call permit scope (``database.batch_privacy_cert``), such a task
    does not keep the permit's external drain count, so a slow tail never holds a
    console-edit drain past its cap; any request it sends anyway under cached
    authority walks live first. Never mark work that calls an STT vendor, an LLM
    or an embedding model. Returns ``fn``.
    """
    setattr(fn, NO_PROVIDER_CALL_ATTR, True)
    return fn


def holds_provider_permit(fn: Callable[..., object]) -> bool:
    """False only for a task marked ``no_provider_call``."""
    return not getattr(fn, NO_PROVIDER_CALL_ATTR, False)
