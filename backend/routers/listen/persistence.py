"""Executor-backed synchronous storage boundary for live listen sessions."""

from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Any, Callable, Dict, List, Optional

from database import _client as firestore_clients, rpc_deadline
from utils.executors import db_executor, run_blocking

# How long ending a session may wait for storage, over all its steps. The SDK allows 300 seconds for each
# read, one after another. 60 is what the SDK gives one write: the transcript loop still saves words while
# the session ends and is cancelled when a closing step fails, so this must not run out before that write.
# A conversation left open is finished later by stale recovery.
CLOSING_STORAGE_SECONDS = 60.0


class _ClosingBudget:
    def __init__(self) -> None:
        self.left = CLOSING_STORAGE_SECONDS

    def run(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        firestore_clients.bind_built_clients()
        started = rpc_deadline.now()
        try:
            with rpc_deadline.rpc_deadline(started + self.left, retry=True):
                return function(*args, **kwargs)
        finally:
            self.left = max(0.0, self.left - (rpc_deadline.now() - started))


_CLOSING: ContextVar[Optional[_ClosingBudget]] = ContextVar('listen_closing_budget', default=None)


def limit_closing_storage() -> None:
    """Limit the calling task's later storage steps. Tasks already running keep their own, longer limits."""
    _CLOSING.set(_ClosingBudget())


class ListenPersistence:
    """Run Firestore/Redis-backed operations without blocking the WS event loop.

    Database modules in this repository expose synchronous functions.  Session
    components receive this small boundary instead of importing those modules,
    making the async/offload contract both explicit and easy to fake in tests.
    """

    async def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        budget = _CLOSING.get()
        if budget is not None:
            return await run_blocking(db_executor, budget.run, function, *args, **kwargs)
        return await run_blocking(db_executor, function, *args, **kwargs)


class ConversationCache:
    """Cache one live conversation without hiding its freshness contract."""

    def __init__(self, loader: Any, monotonic: Any = time.monotonic, refresh_seconds: float = 30.0):
        self.loader = loader
        self.monotonic = monotonic
        self.refresh_seconds = refresh_seconds
        self.data: Optional[Dict[str, Any]] = None
        self.conversation_id: Optional[str] = None
        self.loaded_at = 0.0
        self.protection_level = 'standard'

    async def get(self, conversation_id: Optional[str], *, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
        if not conversation_id:
            return None
        now = self.monotonic()
        stale = now - self.loaded_at >= self.refresh_seconds
        if self.data is None or self.conversation_id != conversation_id or stale or force_refresh:
            data = await self.loader(conversation_id)
            if data:
                self.data = data
                self.conversation_id = conversation_id
                self.loaded_at = now
                self.protection_level = data.get('data_protection_level', 'standard')
            return data
        return self.data

    def update_segments(self, segments: List[Dict[str, Any]]) -> None:
        if self.data is not None:
            self.data['transcript_segments'] = segments

    def clear(self) -> None:
        self.data = None
