"""Executor-backed synchronous storage boundary for live listen sessions."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from utils.executors import db_executor, run_blocking


class ListenPersistence:
    """Run Firestore/Redis-backed operations without blocking the WS event loop.

    Database modules in this repository expose synchronous functions.  Session
    components receive this small boundary instead of importing those modules,
    making the async/offload contract both explicit and easy to fake in tests.
    """

    async def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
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

    def update_segments(self, conversation_id: str, segments: List[Dict[str, Any]]) -> None:
        if self.data is not None and self.conversation_id == conversation_id:
            self.data['transcript_segments'] = segments

    def clear(self) -> None:
        self.data = None
