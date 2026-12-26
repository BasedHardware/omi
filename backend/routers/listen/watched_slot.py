"""One paid display stream per phone, across servers.

``/v4/live-words`` already holds one of the account's places in Redis for each phone while its provider stream can be
open. A watched ``/v4/listen`` session takes the same place for the same phone, so the two are never open together:

- The phone's own live-words connection comes first. A watched session waits while it is there, and when it arrives the
  watched session closes its provider stream and gives the place up; the arriving connection waits for that.
- Of two listening sessions of one phone the later one gets the place, so a session left behind by a reconnect cannot
  keep the words. The earlier one asks again later and never takes the place back while the later one lives.

A place that cannot be read or renewed is not held: no sound is sent without it.
"""

import asyncio
import hashlib
import logging
import time
import uuid
from typing import Any, Callable

from routers.listen import live_words

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.25


class WatchedSlot:
    def __init__(self, uid: str, websocket: Any):
        phone = hashlib.sha256(live_words.device_key(websocket).encode()).hexdigest() + ':'
        self.phone = phone
        self.token = f'{phone}{live_words.LISTENING_MARK}{int(time.time() * 1000):013d}{uuid.uuid4().hex}'
        self.keys = [f'live_words:account_slot:{{{uid}}}:{i}' for i in range(live_words.MAX_ACCOUNT_SESSIONS)]
        self.key: str | None = None
        self.valid_until = 0.0
        self.renew_at = 0.0
        self.busy = False  # The last claim found the place taken by a better claim.
        self._lock = asyncio.Lock()  # A release still on its way must not undo the next claim.

    def held(self) -> bool:
        return self.key is not None and time.monotonic() < self.valid_until

    def _extend(self, started: float) -> None:
        # Ends early enough to cut the provider stream before the place can pass to someone else.
        self.valid_until = started + live_words.SLOT_TTL_SECONDS - live_words.SLOT_CLOSE_MARGIN_SECONDS
        self.renew_at = started + live_words.SLOT_RENEW_SECONDS / 2

    async def claim(self, wanted: Callable[[], bool]) -> bool:
        """Take the phone's place. Waits for an earlier listening session to leave it, while ``wanted()``."""
        async with self._lock:
            return self.held() or await self._claim(wanted)

    async def _claim(self, wanted: Callable[[], bool]) -> bool:
        self.busy = False
        pending = [f'{key}:next' for key in self.keys]
        reserved: str | None = None
        redis: Any = None
        try:
            async with asyncio.timeout(live_words.SLOT_HANDOFF_SECONDS):
                redis = await live_words.get_async_redis_client()
                while wanted():
                    started = time.monotonic()
                    slot = await redis.eval(
                        live_words.SLOT_ADMIT,
                        len(self.keys) * 2,
                        *self.keys,
                        *pending,
                        self.phone,
                        self.token,
                        live_words.SLOT_TTL_SECONDS,
                        live_words.SLOT_HANDOFF_SECONDS + 1,
                    )
                    if slot > 0:
                        self.key, reserved = self.keys[slot - 1], None
                        self._extend(started)
                        return True
                    if slot == 0:
                        self.busy = True
                        return False
                    reserved = pending[-slot - 1]
                    await asyncio.sleep(POLL_SECONDS)
        except Exception as error:
            logger.warning('Watched stream place not taken type=%s', type(error).__name__)
        finally:
            if reserved is not None:
                await live_words.release_account_slot(redis, reserved, self.token)
        return False

    async def renew(self) -> bool:
        """False once the place is lost or somebody with a better claim waits for it."""
        if self.key is None or time.monotonic() < self.renew_at:
            return self.held()
        started = time.monotonic()
        try:
            async with asyncio.timeout(live_words.SLOT_RENEW_SECONDS):
                redis = await live_words.get_async_redis_client()
                kept = await redis.eval(
                    live_words.SLOT_UPDATE, 2, self.key, f'{self.key}:next', self.token, live_words.SLOT_TTL_SECONDS
                )
        except Exception as error:
            logger.warning('Watched stream place not renewed type=%s', type(error).__name__)
            return self.held()  # Until the time already granted runs out.
        if kept != 1:
            self.valid_until = 0.0
            return False
        self._extend(started)
        return True

    async def release(self) -> None:
        """Only after the provider stream is closed: whoever waits for the place opens theirs at once."""
        async with self._lock:
            key, self.key, self.valid_until = self.key, None, 0.0
            if key is None:
                return
            try:
                redis = await live_words.get_async_redis_client()
            except Exception:
                return  # It expires by itself.
            await live_words.release_account_slot(redis, key, self.token)
