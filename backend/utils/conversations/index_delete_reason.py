"""Carry a delete decision through synchronous two-argument search hooks."""

from collections.abc import Callable
from contextvars import ContextVar
from enum import StrEnum
from typing import Any, TypeVar

_T = TypeVar("_T")
current_reason = ContextVar("index_delete_reason", default="unknown")


class IndexDeleteReason(StrEnum):
    RECORDING = "recording"
    DELETED = "deleted"
    DUPLICATE = "duplicate"
    QUARANTINED = "quarantined"
    ENCRYPTED = "encrypted"
    MISSING = "missing"
    EXPLICIT_DELETE = "explicit_delete"
    MERGE = "merge"
    REPAIR = "repair"
    UNKNOWN = "unknown"


def delete_for(reason: str, hook: Callable[..., _T], uid: str, conversation_id: str, **kwargs: Any) -> _T:
    """Preserve hook signatures and restore the previous decision even on failure."""
    token = current_reason.set(reason)
    try:
        return hook(uid, conversation_id, **kwargs)
    finally:
        current_reason.reset(token)
