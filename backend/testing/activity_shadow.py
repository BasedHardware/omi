"""Isolated SCA-4080 synthetic pilot. Never mounted by the production API.

Nest the app lifespan inside pilot_redis(). On shutdown disable intake, discard
queued markers with faults, await the in-flight write and stop the writer. Read
shutdown_report before leaving the harness, which closes the client, reaps Redis
and removes its private directory. Never reconstruct a receipt after restart.
Hosting remains off. R-20261128-01 requires explicit mode, a named metric and a
dated readout before any future hosted shadow.
"""

import asyncio
import os
import secrets
import tempfile
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal, TypedDict, cast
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
    complete: bool
    uid_days: int
    sources: list[SourceReport]


# Membership is scoped to the child lifetime. A path or URL is never evidence.
_active_clients: dict[Redis, int] = {}


@asynccontextmanager
async def pilot_redis() -> AsyncIterator[Redis]:
    """Create the only accepted client. No external endpoint or app configuration."""
    with tempfile.TemporaryDirectory(prefix="activity-shadow-", dir="/tmp") as directory:
        socket = Path(directory) / "redis.sock"
        process = await asyncio.create_subprocess_exec(
            "redis-server",
            "--port",
            "0",
            "--unixsocket",
            str(socket),
            "--unixsocketperm",
            "700",
            "--save",
            "",
            "--appendonly",
            "no",
            cwd=directory,
            stdout=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(3):
                while not socket.is_socket() or socket.is_symlink():
                    if process.returncode is not None:
                        raise RuntimeError("disposable Redis exited during startup")
                    await asyncio.sleep(0.01)
            if process.returncode is not None:
                raise RuntimeError("disposable Redis exited during startup")
            async with Redis(
                unix_socket_path=str(socket),
                decode_responses=True,
                socket_connect_timeout=REDIS_TIMEOUT,
                socket_timeout=REDIS_TIMEOUT,
                retry=Retry(NoBackoff(), 0),
                max_connections=1,
            ) as client:
                _active_clients[client] = os.getpid()
                try:
                    yield client
                finally:
                    del _active_clients[client]
        finally:
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=3)
                except TimeoutError:
                    process.kill()
                    await process.wait()


class SyntheticShadow:
    def __init__(
        self,
        day: date,
        tokens: Mapping[str, str],
        manifest: Mapping[UUID, ExpectedMarker],
        redis: Redis,
        *,
        expected_sources: frozenset[tuple[str, str]],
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
        if not expected_sources or len(expected_sources | empty_sources) > MAX_FIXTURES:
            raise ValueError("pilot requires a bounded, independent source roster")
        self.expected_sources = expected_sources
        self.empty_sources = empty_sources
        if _active_clients.get(redis) != os.getpid():
            raise ValueError("pilot requires an active test-owned Redis client")
        self.redis = redis
        self.shutdown_report: ShadowReport | None = None
        self._stopped = False
        self.enabled = enabled
        self.queue: asyncio.Queue[tuple[str, UUID]] = asyncio.Queue(maxsize=QUEUE_DEPTH)
        self.applied: set[UUID] = set()
        self.faults: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.max_lag: dict[tuple[str, str], float] = defaultdict(float)
        self.attempts = 0
        self.next_attempt = 0.0

    @asynccontextmanager
    async def session(self, clock: Callable[[], datetime]) -> AsyncIterator[None]:
        if self._stopped:
            raise RuntimeError("a stopped pilot cannot be restarted")
        async with asyncio.TaskGroup() as tasks:
            writer = tasks.create_task(self.run())
            try:
                yield
            finally:
                self.disable()
                await self.queue.join()
                writer.cancel()
                await asyncio.gather(writer, return_exceptions=True)
                self._stopped = True
                self.shutdown_report = await self.report(now=clock())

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
        if _active_clients.get(self.redis) != os.getpid():
            self._skip(observation_id, "target_unverified")
            self.disable()
            return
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

    async def report(self, *, now: datetime) -> ShadowReport:
        """Audit the stopped pilot against the day's roster, explicit zeros and authenticated manifest."""
        groups: dict[tuple[str, str], set[UUID]] = defaultdict(set)
        for observation_id, marker in self.manifest.items():
            groups[marker.platform, marker.source].add(observation_id)

        # One isolated hash holds at most two fields per admitted fixture.
        audit_faults: set[str] = set()
        if not self._stopped or self.enabled or _active_clients.get(self.redis) != os.getpid():
            rows: dict[str, str] = {}
            audit_faults.add("shutdown_unverified")
        else:
            try:
                # redis-py shares the hgetall signature between sync and async clients.
                read = cast(Awaitable[dict[str, str]], self.redis.hgetall(self.key))
                rows = await asyncio.wait_for(read, timeout=REDIS_TIMEOUT)
            except (TimeoutError, RedisError, UnicodeDecodeError):
                rows = {}
                audit_faults.add("audit_unavailable")
        persisted = {field: uid for field, uid in rows.items() if field.startswith("obs:")}
        if persisted.keys() - {f"obs:{key}" for key in self.manifest}:
            # An unknown observation cannot be attributed to any one source.
            audit_faults.add("unexpected_observation")

        users: set[str] = set()
        sources: list[SourceReport] = []
        for group in sorted(self.expected_sources | self.empty_sources | groups.keys()):
            expected = groups.get(group, set())
            faults = audit_faults.union(self.faults.get(group, ()))
            if group not in self.expected_sources:
                faults.add("unexpected_source")
            if group in self.empty_sources:
                if expected:
                    faults.add("inconsistent_zero")
            elif not expected:
                faults.add("missing_source")

            applied = 0
            for key in expected:
                uid = persisted.get(f"obs:{key}")
                if uid is None:
                    if key in self.applied and "audit_unavailable" not in faults:
                        faults.add("missing_observation")
                elif uid != self.manifest[key].uid:
                    faults.add("uid_mismatch")
                elif key in self.applied:
                    users.add(uid)
                    applied += 1

            sources.append(
                {
                    "platform": group[0],
                    "source": group[1],
                    "expected": len(expected),
                    "applied": applied,
                    "max_lag_seconds": self.max_lag.get(group),
                    "faults": sorted(faults),
                    "complete": now >= self.cutoff and applied == len(expected) and not faults,
                }
            )
        return {"complete": all(row["complete"] for row in sources), "uid_days": len(users), "sources": sources}


def create_app(shadow: SyntheticShadow, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with shadow.session(clock):
            yield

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
