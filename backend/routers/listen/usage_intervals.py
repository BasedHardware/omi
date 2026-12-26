"""Live usage as fixed intervals, each counted once however often its write is tried.

A flush freezes its numbers, hour and key before the first write. A write whose reply was lost is repeated under the
same key and changes nothing; a failed one stays owed, and is still tried for a minute after the session has closed.
"""

from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
import logging
from typing import Any, Awaitable, Callable
from uuid import uuid4

from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

AFTER_CLOSE_RETRY_SECONDS = (1, 2, 4, 8, 16, 32)


class LiveUsage:
    def __init__(self) -> None:
        self._session = uuid4().hex
        self._count = 0
        self._owed: deque[dict[str, Any]] = deque()
        self._lock = asyncio.Lock()

    @property
    def owed_seconds(self) -> int:
        """Transcription seconds the store does not hold yet."""
        return sum(interval.get('transcription_seconds', 0) for interval in self._owed)

    def owe(self, **numbers: Any) -> None:
        self._count += 1
        self._owed.append(
            {
                **numbers,
                'idempotency_key': f'live-usage-{self._session}-{self._count}',
                'recorded_at': datetime.now(timezone.utc),
            }
        )

    async def settle(self, write: Callable[..., Awaitable[Any]]) -> bool:
        """Write every owed interval, oldest first; False when one failed and stays owed."""
        async with self._lock:
            while self._owed:
                try:
                    await write(**self._owed[0])
                except Exception as error:
                    logger.error(
                        'Live usage write failed; %d interval(s) owed type=%s', len(self._owed), type(error).__name__
                    )
                    return False
                self._owed.popleft()
            return True

    async def settle_after_close(self, write: Callable[..., Awaitable[Any]]) -> None:
        try:
            for delay in AFTER_CLOSE_RETRY_SECONDS:
                await asyncio.sleep(delay)
                if await self.settle(write):
                    return
        finally:
            if self._owed:  # every try failed, or the server is stopping
                logger.error('Live usage lost intervals=%d seconds=%d', len(self._owed), self.owed_seconds)
                record_fallback(
                    component='usage_publication',
                    from_mode='publish',
                    to_mode='skip',
                    reason='other',
                    outcome='exhausted',
                    log=logger,
                )
