"""Count each time the main window loads with the default auth storage.

No sign-in. The body is one of two words. We store nothing about the sender and log nothing about the request.
"""

import asyncio
import os
import time
from hashlib import blake2b

from fastapi import APIRouter, HTTPException, Request, Response
from redis.exceptions import RedisError
from starlette.requests import ClientDisconnect

from database.auth_storage_starts import count_start
from utils.executors import ExecutorSaturatedError, auth_storage_starts_executor, run_blocking

router = APIRouter()

PLATFORMS = {b'windows': 'windows', b'other': 'other'}
MAX_BYTES = max(map(len, PLATFORMS))


class AddressLimit:
    """At most `per_address` requests an hour from one address, in this process only.

    Addresses are kept in memory as hashes under a random key. Both are dropped every
    hour. A full table refuses new addresses.
    """

    def __init__(self, per_address: int = 10, max_addresses: int = 10_000, window: float = 3600) -> None:
        self.per_address, self.max_addresses, self.window = per_address, max_addresses, window
        self.reset()

    def reset(self) -> None:
        self._started = time.monotonic()
        self._key = os.urandom(16)
        self._seen: dict[bytes, int] = {}

    def admit(self, address: str) -> bool:
        if time.monotonic() - self._started >= self.window:
            self.reset()
        subject = blake2b(address.encode(), key=self._key, digest_size=16).digest()
        used = self._seen.get(subject, 0)
        if used >= self.per_address or (not used and len(self._seen) >= self.max_addresses):
            return False
        self._seen[subject] = used + 1
        return True


address_limit = AddressLimit()


def _client_address(request: Request) -> str:
    # Google's load balancer appends "<client>, <load balancer>". Entries before those are the caller's own.
    forwarded = ','.join(request.headers.getlist('x-forwarded-for')).split(',')
    if len(forwarded) >= 2:
        return forwarded[-2].strip()
    return request.client.host if request.client else ''


async def _read_platform(request: Request) -> str | None:
    raw = bytearray()
    try:
        async with asyncio.timeout(5):
            async for chunk in request.stream():
                raw.extend(chunk[: MAX_BYTES + 1])
                if len(raw) > MAX_BYTES:
                    return None
    except (TimeoutError, ClientDisconnect):
        return None
    return PLATFORMS.get(bytes(raw))


@router.post('/v1/telemetry/auth-storage-starts', tags=['telemetry'], status_code=204)
async def auth_storage_start(request: Request) -> Response:
    if not address_limit.admit(_client_address(request)):
        raise HTTPException(status_code=429)
    platform = await _read_platform(request)
    if platform is None:
        raise HTTPException(status_code=422)
    try:
        await run_blocking(auth_storage_starts_executor, count_start, platform)
    except (ExecutorSaturatedError, RedisError):
        raise HTTPException(status_code=503) from None
    return Response(status_code=204)
