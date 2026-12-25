"""Fleet-wide background Flex expansion gate. All request-side work is local."""

import asyncio
import os
import time
from dataclasses import dataclass
from uuid import uuid4

from prometheus_client import Counter, Gauge

from database.redis_connection import create_bounded_redis_client
from utils.executors import db_executor, run_blocking

INTERVAL = 10
MAX_AGE = 30
RECOVERY = 60
WINDOW = 900
BASELINE = frozenset({'omi:auto:memory-l1', 'omi:auto:conversation-v3-outline', 'omi:auto:conversation-v3-summary'})
DECISIONS = Counter('llm_gateway_flex_expansion_total', 'Incremental Flex admission checks', ['decision'])
SAMPLES = Gauge('llm_gateway_flex_window', 'Latest shared Flex counts by window in seconds', ['seconds', 'kind'])
COVERAGE = Counter('llm_gateway_flex_coverage_total', 'Shared Flex sample coverage checks', ['result'])
EARLY_WAKES = Counter('llm_gateway_flex_early_wakes_total', 'Refresh timers that fired before the tick boundary')
ERRORS = Counter('llm_gateway_flex_refresh_errors_total', 'Failed Flex window refreshes')


@dataclass
class Gate:
    attempts: int = 0
    fallbacks: int = 0
    healthy_since: float | None = None
    updated: float | None = None

    def observe(self, attempts: list[int], fallbacks: list[int], now: float) -> None:
        # Newest buckets first. Compare integers so exactly 5% always closes.
        healthy = sum(attempts[: MAX_AGE // INTERVAL]) > 0
        for seconds, minimum in ((60, 20), (WINDOW, 100)):
            n = sum(attempts[: seconds // INTERVAL])
            failures = sum(fallbacks[: seconds // INTERVAL])
            SAMPLES.labels(str(seconds), 'attempt').set(n)
            SAMPLES.labels(str(seconds), 'http_429').set(failures)
            healthy &= n >= minimum and 20 * failures < n
        if not healthy:
            self.healthy_since = None
        elif self.healthy_since is None or self.updated is None or now - self.updated >= MAX_AGE:
            self.healthy_since = now
        self.updated = now

    def allows(self) -> bool:
        now = time.monotonic()
        allowed = (
            self.updated is not None
            and now - self.updated < MAX_AGE
            and self.healthy_since is not None
            and self.updated - self.healthy_since >= RECOVERY
        )
        DECISIONS.labels('allow' if allowed else 'hold').inc()
        return allowed


gate = Gate()


def exchange(worker: str, tick: int, attempts: int, fallbacks: int) -> tuple[list[int], list[int]]:
    # Each field is one worker's complete report, including idle ticks. Read
    # only closed ticks so the first publisher never sees a partial fleet.
    # Dev shares Redis with production. Use the stage pinned by the gateway charts.
    stage = os.getenv('LLM_GATEWAY_IDEMPOTENCY_ENVIRONMENT', '').strip()
    if stage not in {'dev', 'prod', 'local'}:
        COVERAGE.labels('invalid_stage').inc()
        return [], []
    prefix = f'gateway:flex:v2:{stage}'
    pipe = create_bounded_redis_client(0.2).pipeline(transaction=True)
    key = f'{prefix}:{tick}'
    pipe.hset(key, worker, f'{attempts} {fallbacks}')
    pipe.expire(key, WINDOW + 2 * INTERVAL)
    for offset in range(1, WINDOW // INTERVAL + 2):
        pipe.hgetall(f'{prefix}:{tick - offset}')
    _, _, *reports = pipe.execute()

    # Anchor membership one tick before the window. A disappearing worker
    # must still invalidate the oldest tick, even when all peers kept writing.
    workers = reports.pop().keys()
    if worker not in workers and worker.encode() not in workers:
        COVERAGE.labels('missing_reporter' if workers else 'missing_anchor').inc()
        return [], []
    totals, errors = [], []
    for bucket in reports:
        if bucket.keys() != workers:
            COVERAGE.labels('membership_change' if bucket else 'missing_tick').inc()
            return [], []
        n = failures = 0
        for report in bucket.values():
            count, rejected = report.split()
            n += int(count)
            failures += int(rejected)
        totals.append(n)
        errors.append(failures)
    COVERAGE.labels('complete').inc()
    return totals, errors


async def refresh() -> None:
    worker = uuid4().hex
    while True:
        # uvloop can round a sleep down to milliseconds. Publishing early
        # overwrites the previous report and can leave the intended tick empty
        # once the Redis round trip carries us past the boundary.
        now = time.time()
        boundary = (int(now) // INTERVAL + 1) * INTERVAL
        await asyncio.sleep(boundary - now)
        now = time.time()
        while now < boundary:
            EARLY_WAKES.inc()
            await asyncio.sleep(max(0.001, boundary - now))
            now = time.time()
        # Snapshot on the serving event loop. Never replay an ambiguous write.
        tick = int(now) // INTERVAL
        attempts, fallbacks = gate.attempts, gate.fallbacks
        gate.attempts = gate.fallbacks = 0
        started = time.monotonic()
        try:
            counts, errors = await run_blocking(db_executor, exchange, worker, tick, attempts, fallbacks)
            gate.observe(counts, errors, started)
        except Exception:
            ERRORS.inc()
            gate.healthy_since = None
            # Break continuity even if Redis committed but the reply was lost.
            worker = uuid4().hex
