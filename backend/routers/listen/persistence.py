"""Executor-backed synchronous storage boundary for live listen sessions."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from typing import Any, Callable, Dict, List, Optional

from database import _client as firestore_clients, rpc_deadline
from utils.executors import db_executor, run_blocking

# How long ending a session may wait for storage, over all its steps. The SDK allows 300 seconds for each
# read, one after another. 60 is what the SDK gives one write: the transcript loop still saves words while
# the session ends and is cancelled when a closing step fails, so this must not run out before that write.
# A conversation left open is finished later by stale recovery.
CLOSING_STORAGE_SECONDS = 60.0


class _ClosingStep:
    """One storage step. It starts before the deadline or never, and once started it is not cut short."""

    def __init__(self, deadline: float) -> None:
        self.deadline = deadline
        self._lock = threading.Lock()
        self._started = False
        self._refused = False

    def refuse(self) -> bool:
        """Keep a step that still waits for a worker from ever running. False when it already runs."""
        with self._lock:
            self._refused = not self._started
            return self._refused

    def run(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self._refused or rpc_deadline.now() >= self.deadline:
                raise rpc_deadline.RpcDeadlineExceeded('closing storage step not started: limit passed')
            self._started = True
        firestore_clients.bind_built_clients()
        with rpc_deadline.rpc_deadline(self.deadline, retry=True):
            return function(*args, **kwargs)


class _ClosingBudget:
    """Time left for storage. It runs while any step is waiting for a worker or running."""

    def __init__(self) -> None:
        self.left = CLOSING_STORAGE_SECONDS
        self._steps = 0
        self._since = 0.0

    async def call(self, executor: ThreadPoolExecutor, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if not self._steps:
            self._since = rpc_deadline.now()
        self._steps += 1
        step = _ClosingStep(self._since + self.left)
        task = asyncio.ensure_future(run_blocking(executor, step.run, function, *args, **kwargs))
        try:
            await asyncio.wait({task}, timeout=max(0.0, step.deadline - rpc_deadline.now()))
            if not task.done() and step.refuse():
                raise rpc_deadline.RpcDeadlineExceeded('closing storage step not started: workers busy')
            return await task  # A write under way is followed to its end; its Firestore calls stop at the deadline.
        finally:
            if not task.done():
                step.refuse()
                task.cancel()  # Leaves the queue. A worker that already runs the step finishes it.
            self._steps -= 1
            if not self._steps:
                self.left = max(0.0, self.left - (rpc_deadline.now() - self._since))


_CLOSING: ContextVar[Optional[_ClosingBudget]] = ContextVar('listen_closing_budget', default=None)


def limit_closing_storage() -> None:
    """Limit the calling task's later storage steps. Tasks already running keep their own, longer limits."""
    _CLOSING.set(_ClosingBudget())


async def run_storage(executor: ThreadPoolExecutor, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """``run_blocking``, inside the closing limit once the calling task has one."""
    budget = _CLOSING.get()
    if budget is None:
        return await run_blocking(executor, function, *args, **kwargs)
    return await budget.call(executor, function, *args, **kwargs)


class ListenPersistence:
    """Run Firestore/Redis-backed operations without blocking the WS event loop.

    Database modules in this repository expose synchronous functions.  Session
    components receive this small boundary instead of importing those modules,
    making the async/offload contract both explicit and easy to fake in tests.
    """

    async def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await run_storage(db_executor, function, *args, **kwargs)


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
