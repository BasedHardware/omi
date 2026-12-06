"""Isolated SCA-4080 synthetic pilot. Never mounted by the production API."""

import asyncio
import secrets
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal, TypedDict
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

MAX_BODY_BYTES = 2048
MAX_FIXTURES = 100
QUEUE_DEPTH = 16
REDIS_TIMEOUT = 0.05
WRITE_INTERVAL = 1.0

_RECORD = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2], ARGV[3], '1')
redis.call('EXPIREAT', KEYS[1], ARGV[4])
return 1
"""


class Marker(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: UUID
    occurred_at: AwareDatetime
    platform: Literal["ios", "android", "macos", "integrations"]
    source: Literal["saved_capture", "foreground", "interactive_mcp"]


@dataclass(frozen=True)
class ExpectedMarker:
    uid: str
    platform: str
    source: str


class SourceReport(TypedDict):
    platform: str
    source: str
    expected: int
    applied: int
    max_lag_seconds: float | None
    faults: list[str]
    complete: bool


class ShadowReport(TypedDict):
    uid_days: int
    sources: list[SourceReport]


class SyntheticShadow:
    def __init__(
        self,
        day: date,
        tokens: Mapping[str, str],
        manifest: Mapping[UUID, ExpectedMarker],
        redis: Redis,
        *,
        enabled: bool = False,
        empty_sources: frozenset[tuple[str, str]] = frozenset(),
    ):
        if len(manifest) > MAX_FIXTURES or not tokens or len(tokens) > MAX_FIXTURES:
            raise ValueError("synthetic cohort or manifest exceeds pilot bounds")
        if any(not token or not uid.startswith("synthetic-") for token, uid in tokens.items()):
            raise ValueError("pilot credentials must identify synthetic accounts")
        if any(marker.uid not in tokens.values() for marker in manifest.values()):
            raise ValueError("manifest contains an account outside the pilot cohort")
        self.day = day
        self.day_end = datetime.combine(day + timedelta(days=1), datetime.min.time(), UTC)
        self.cutoff = self.day_end + timedelta(days=1)
        self.key = f"act:shadow:v1:{uuid4().hex}:{day.isoformat()}"
        self.tokens = dict(tokens)
        self.manifest = dict(manifest)
        self.empty_sources = empty_sources
        self.redis = redis
        self.enabled = enabled
        self.queue: asyncio.Queue[tuple[str, UUID]] = asyncio.Queue(maxsize=QUEUE_DEPTH)
        self.applied: set[UUID] = set()
        self.faults: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.max_lag: dict[tuple[str, str], float] = defaultdict(float)
        self.attempts = 0
        self.next_attempt = 0.0

    def authenticate(self, header: str) -> str:
        scheme, _, token = header.partition(" ")
        for configured, uid in self.tokens.items():
            if scheme.lower() == "bearer" and secrets.compare_digest(token.encode(), configured.encode()):
                return uid
        raise HTTPException(401, "synthetic pilot credential required")

    def _skip(self, observation_id: UUID, reason: str) -> None:
        marker = self.manifest[observation_id]
        self.faults[marker.platform, marker.source].add(reason)

    def disable(self) -> None:
        self.enabled = False
        while not self.queue.empty():
            _, observation_id = self.queue.get_nowait()
            self._skip(observation_id, "disabled")
            self.queue.task_done()

    def admit(self, uid: str, marker: Marker, received_at: datetime) -> None:
        observation_id = marker.observation_id
        expected = self.manifest.get(observation_id)
        if expected is None or expected.uid != uid:
            raise HTTPException(403, "marker is outside this synthetic manifest")
        if (marker.platform, marker.source) != (expected.platform, expected.source):
            raise HTTPException(422, "marker does not match its manifest")
        if marker.occurred_at.astimezone(UTC).date() != self.day:
            raise HTTPException(422, "marker must belong to the pilot UTC day")
        group = expected.platform, expected.source
        lag = (received_at - marker.occurred_at).total_seconds()
        self.max_lag[group] = max(self.max_lag[group], lag)
        if received_at >= self.cutoff:
            self._skip(observation_id, "late")
        elif not self.enabled:
            self._skip(observation_id, "disabled")
        elif self.queue.full():
            self._skip(observation_id, "queue_full")
            self.disable()
        else:
            self.queue.put_nowait((uid, observation_id))

    async def run(self) -> None:
        while True:
            uid, observation_id = await self.queue.get()
            try:
                await self._write(uid, observation_id)
            finally:
                self.queue.task_done()

    async def _write(self, uid: str, observation_id: UUID) -> None:
        if observation_id in self.applied:
            return
        if time.monotonic() < self.next_attempt:
            self._skip(observation_id, "rate_cap")
            self.disable()
            return
        self.next_attempt = time.monotonic() + WRITE_INTERVAL
        self.attempts += 1
        try:
            await asyncio.wait_for(
                self.redis.execute_command(
                    "EVAL",
                    _RECORD,
                    1,
                    self.key,
                    f"obs:{observation_id}",
                    uid,
                    f"uid:{uid}",
                    int((self.day_end + timedelta(days=3)).timestamp()),
                ),
                timeout=REDIS_TIMEOUT,
            )
        except (TimeoutError, RedisError):
            self._skip(observation_id, "redis_failure")
            self.disable()
        else:
            self.applied.add(observation_id)

    def report(self, persisted_ids: set[UUID], *, audit_available: bool, now: datetime) -> ShadowReport:
        """Compare an independent manifest and a Redis readback after stopping the pilot."""
        groups: dict[tuple[str, str], set[UUID]] = defaultdict(set, {group: set() for group in self.empty_sources})
        for observation_id, marker in self.manifest.items():
            groups[marker.platform, marker.source].add(observation_id)
        observed = self.applied & persisted_ids
        return {
            "uid_days": len({self.manifest[key].uid for key in observed}),
            "sources": [
                {
                    "platform": platform,
                    "source": source,
                    "expected": len(expected),
                    "applied": len(observed & expected),
                    "max_lag_seconds": self.max_lag.get((platform, source)),
                    "faults": sorted(self.faults.get((platform, source), ())),
                    "complete": (
                        audit_available
                        and now >= self.cutoff
                        and expected <= observed
                        and not self.faults.get((platform, source))
                    ),
                }
                for (platform, source), expected in sorted(groups.items())
            ],
        }


def pilot_redis(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=REDIS_TIMEOUT,
        socket_timeout=REDIS_TIMEOUT,
        retry=Retry(NoBackoff(), 0),
        max_connections=1,
    )


def create_app(shadow: SyntheticShadow, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with asyncio.TaskGroup() as tasks:
            writer = tasks.create_task(shadow.run())
            try:
                yield
            finally:
                shadow.disable()
                await shadow.queue.join()
                writer.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    async def receive(request: Request) -> dict[str, bool]:
        uid = shadow.authenticate(request.headers.get("authorization", ""))
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise HTTPException(413, "synthetic marker exceeds pilot size")
            body.extend(chunk)
        try:
            marker = Marker.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "invalid synthetic marker") from None
        shadow.admit(uid, marker, clock())
        return {"accepted": True}

    app.add_api_route("/synthetic-activity", receive, methods=["POST"], status_code=202)
    return app
