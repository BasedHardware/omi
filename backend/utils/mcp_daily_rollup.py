"""Daily MCP activity rollup: cumulative PostHog snapshots per uid/client/UTC day (SCA-3665).

The server no longer emits ``MCP Tool Use Succeeded`` (one PostHog event per
successful call, about 71k a day, 80% from a few always-on streams); historical
rows remain, and this rollup is the record. The Omi TV MCP
DAU/WAU/MAU only needs, per uid/client/UTC day, the qualifying call count and
the cadence statistics ``web/admin/lib/wall-mcp.ts`` uses to exclude
unattended streams. This module keeps those statistics in Redis and emits
cumulative ``MCP Daily Activity`` snapshots. Keep the first and qualifying
snapshots prompt, then combine repeat updates until the next flush. The
closing sweep still drains every dirty key regardless of its due time.

Writes per successful call: one atomic Lua call on the key's hash, its TTL and
the day's dirty set. ``plan_tier`` is passed in by the caller from the plan the
daily-cap admission already resolved. This module never reads a subscription.
``MCP_ROLLUP_COALESCE_ENABLED`` controls the repeat delay independently of
``MCP_DAILY_ROLLUP_ENABLED``. Both default on. Every failure is fail-open.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import database.redis_db as redis_db
from utils.executors import db_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.product_telemetry import emit_product_event, get_server_posthog_client

logger = logging.getLogger(__name__)

MCP_DAILY_ACTIVITY = "MCP Daily Activity"
ROLLUP_SCHEMA_VERSION = 1
KEY_PREFIX = "mcp:roll"
DIRTY_PREFIX = "mcp:roll:dirty"
KEY_TTL_SECONDS = 3 * 86400
FLUSH_DELAY_SECONDS = 1800
REPEAT_DELAY_SECONDS = 7200
COALESCE_ENV = "MCP_ROLLUP_COALESCE_ENABLED"
SWEEP_INTERVAL_SECONDS = 60
SWEEP_BATCH = 500
QUALIFYING_INITIATORS = frozenset({"user", "unknown"})
ENABLED_ENV = "MCP_DAILY_ROLLUP_ENABLED"
# Closed enum for PostHog segmentation; anything else, or no plan, is ``unknown``.
PLAN_TIERS = frozenset({"basic", "plus", "operator", "architect", "unlimited"})

# KEYS[1] stats hash, KEYS[2] dirty zset. ARGV: tool, eligible (0/1), flush delay, ttl,
# an optional fixed Redis clock in seconds (tests only; production passes ''),
# the successful call's timestamp in seconds, the bounded agent label
# (config.mcp_agents; '' skips it) and the bounded plan tier ('' or 'unknown' skips it,
# so an unresolved call never overwrites a known tier), repeat delay and sweep interval.
# Agent counts share the hash, preserving the key and reader. Redis TIME orders cadence. Success
# time is retained separately for reader-window attribution.
# Redis TIME orders calls across instances, so gaps are never negative. Gaps are
# whole seconds, matching dateDiff('second', ...) on the raw stream. Ineligible
# (scheduled_agent) calls count only toward ``raw``, as in the raw reader.
_RECORD = """
local now = tonumber(ARGV[5]) or tonumber(redis.call('TIME')[1])
local success = tonumber(ARGV[6]) or now
local key = KEYS[1]
-- NX below sets a deadline only for a new dirty cycle. Before incrementing,
-- n >= 2 then means a prior claim already covered wall-mcp.ts's daily minimum.
-- Keep the usual delay near midnight so repeats aren't pushed into tomorrow.
local delay = tonumber(ARGV[3])
local repeat_delay = tonumber(ARGV[9])
if repeat_delay > delay and now % 86400 + repeat_delay + tonumber(ARGV[10]) < 86400
    and tonumber(redis.call('HGET', key, 'n') or '0') >= 2 then
  delay = repeat_delay
end
redis.call('HINCRBY', key, 'raw', 1)
if ARGV[7] and ARGV[7] ~= '' then redis.call('HINCRBY', key, 'a:' .. ARGV[7], 1) end
if ARGV[8] and ARGV[8] ~= '' and ARGV[8] ~= 'unknown' then redis.call('HSET', key, 'plan', ARGV[8]) end
if ARGV[2] == '1' then
  local last = tonumber(redis.call('HGET', key, 'last') or '-1')
  if last < 0 then
    redis.call('HSET', key, 'first', now)
  else
    local gap = now - last
    if gap > 0 then
      redis.call('HINCRBY', key, 'pg', 1)
      redis.call('HINCRBY', key, 'sg', gap)
      redis.call('HINCRBY', key, 'sg2', gap * gap)
    end
  end
  redis.call('HSET', key, 'last', now)
  local last_success = tonumber(redis.call('HGET', key, 'last_success') or '-1')
  if success > last_success then redis.call('HSET', key, 'last_success', success) end
  redis.call('HINCRBY', key, 'n', 1)
  local t = redis.call('HINCRBY', key, 't:' .. ARGV[1], 1)
  local dom = tonumber(redis.call('HGET', key, 'dom') or '0')
  if t > dom then redis.call('HSET', key, 'dom', t) end
end
redis.call('EXPIRE', key, tonumber(ARGV[4]))
redis.call('ZADD', KEYS[2], 'NX', now + delay, key)
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[4]))
return now
"""

# Fetch and claim atomically. If the Redis read fails, the dirty entry stays
# available to another sweep. Also recheck the due score after listing keys.
_CLAIM = """
local score = redis.call('ZSCORE', KEYS[1], KEYS[2])
if not score or (ARGV[1] ~= '+inf' and tonumber(score) > tonumber(ARGV[1])) then return {} end
local stats = redis.call('HGETALL', KEYS[2])
redis.call('ZREM', KEYS[1], KEYS[2])
return stats
"""


def record_rollup_degradation(stage: str, action: str, reason: str) -> None:
    record_fallback(
        component='mcp_daily_rollup',
        from_mode=stage,
        to_mode=action,
        reason=reason,
        outcome='degraded',
        log=logger,
    )


def _enabled(name: str) -> bool:
    raw = os.getenv(name)
    return raw is None or raw.strip().lower() not in {"0", "false", "off", "no"}


def enabled() -> bool:
    return _enabled(ENABLED_ENV)


def plan_tier_enum(value: Any) -> str:
    return value if isinstance(value, str) and value in PLAN_TIERS else "unknown"


def _day(now: datetime) -> str:
    return now.strftime("%Y%m%d")


def stats_key(day: str, uid: str, client: str) -> str:
    return f"{KEY_PREFIX}:{day}:{client}:{uid}"


def dirty_key(day: str) -> str:
    return f"{DIRTY_PREFIX}:{day}"


def record_success(
    *,
    uid: str,
    client: str,
    tool: str,
    initiator: str,
    now: Optional[datetime] = None,
    redis: Any = None,
    clock_s: Optional[int] = None,
    agent: str = "",
    plan_tier: str = "unknown",
) -> bool:
    """Accumulate one successful call; returns False when skipped or Redis failed."""
    if not enabled() or not uid:
        return False
    r = redis if redis is not None else redis_db.r
    success_at = now or datetime.now(timezone.utc)
    if success_at.tzinfo is None:
        success_at = success_at.replace(tzinfo=timezone.utc)
    success_at = success_at.astimezone(timezone.utc)
    day = _day(success_at)
    eligible = "1" if initiator in QUALIFYING_INITIATORS else "0"
    try:
        r.eval(
            _RECORD,
            2,
            stats_key(day, uid, client),
            dirty_key(day),
            tool,
            eligible,
            FLUSH_DELAY_SECONDS,
            KEY_TTL_SECONDS,
            "" if clock_s is None else str(int(clock_s)),
            str(int(success_at.timestamp())),
            agent or "",
            plan_tier_enum(plan_tier),
            REPEAT_DELAY_SECONDS if _enabled(COALESCE_ENV) else FLUSH_DELAY_SECONDS,
            SWEEP_INTERVAL_SECONDS,
        )
    except Exception:  # noqa: BLE001 - telemetry must fail open
        record_rollup_degradation('redis_record', 'skip', 'unavailable')
        return False
    return True


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def snapshot_properties(day: str, client: str, stats: dict) -> dict:
    """Cumulative counters for one uid/client/UTC day; the reader keeps the largest raw count."""
    fields = {_text(k): _text(v) for k, v in stats.items()}
    as_int = lambda name: int(fields.get(name, "0") or 0)  # noqa: E731
    first, last = as_int("first"), as_int("last")
    # Fall back to the old processing-time field while a pre-fix Redis key is
    # waiting for its first success under the new writer.
    last_success = as_int("last_success") or last
    # Agent attribution: the label with the most calls this day (ties break by
    # name) and how many distinct labels were seen. Additive fields: schema
    # version 1 readers ignore them.
    agent_calls = {name[2:]: as_int(name) for name in fields if name.startswith("a:")}
    agent = max(sorted(agent_calls), key=lambda name: agent_calls[name]) if agent_calls else "unknown"
    return {
        "utc_day": f"{day[:4]}-{day[4:6]}-{day[6:]}",
        "client": client,
        "raw_calls": as_int("raw"),
        "calls": as_int("n"),
        "positive_gaps": as_int("pg"),
        "sum_gap_s": as_int("sg"),
        "sum_gap_sq_s": as_int("sg2"),
        "span_s": max(0, last - first) if as_int("n") else 0,
        "dominant_tool_calls": as_int("dom"),
        "agent": agent,
        "agent_count": len(agent_calls),
        "plan_tier": plan_tier_enum(fields.get("plan")),
        "last_call_at": datetime.fromtimestamp(last_success, timezone.utc).isoformat() if as_int("n") else None,
        "last_call_s": last_success if as_int("n") else 0,
        "schema_version": ROLLUP_SCHEMA_VERSION,
        "source_platform": "mcp",
        "$process_person_profile": False,
    }


def flush_due(
    emit: Callable[..., bool], *, now: Optional[datetime] = None, redis: Any = None, batch: int = SWEEP_BATCH
) -> int:
    """Emit snapshots for today's due keys and every key of earlier days still dirty.

    ZREM is the claim: across instances exactly one sweeper emits a given
    dirty entry. A later call re-adds the key, so the next snapshot follows.
    A snapshot the capture client refuses is re-queued for the next sweep.
    """
    if not enabled():
        return 0
    r = redis if redis is not None else redis_db.r
    now = now or datetime.now(timezone.utc)
    emitted = 0
    for offset, cutoff in ((0, now.timestamp()), (1, "+inf"), (2, "+inf")):
        day = _day(now - timedelta(days=offset))
        dirty = dirty_key(day)
        try:
            members = r.zrangebyscore(dirty, "-inf", cutoff, start=0, num=batch)
        except Exception:  # noqa: BLE001
            record_rollup_degradation('redis_sweep', 'retry', 'unavailable')
            continue
        for member in members:
            key = _text(member)
            try:
                fields = r.eval(_CLAIM, 2, dirty, key, cutoff)
            except Exception:  # noqa: BLE001
                record_rollup_degradation('redis_claim', 'retry', 'unavailable')
                continue
            if not fields:
                continue
            try:
                _, _, key_day, client, uid = key.split(":", 4)
                accepted = emit(
                    uid=uid,
                    event=MCP_DAILY_ACTIVITY,
                    properties=snapshot_properties(key_day, client, dict(zip(fields[::2], fields[1::2]))),
                    timestamp=now,
                )
            except Exception:  # noqa: BLE001 - retry the claimed snapshot
                accepted = False
            if accepted:
                emitted += 1
                continue
            record_rollup_degradation('posthog_capture', 'retry', 'enqueue_failed')
            try:
                # A concurrent success may have scheduled a long repeat while
                # capture was in flight. Retry sooner without delaying an earlier claim.
                coalesce = _enabled(COALESCE_ENV)
                r.zadd(dirty, {key: now.timestamp() + SWEEP_INTERVAL_SECONDS}, lt=coalesce, nx=not coalesce)
            except Exception:  # noqa: BLE001
                record_rollup_degradation('redis_requeue', 'skip', 'unavailable')
    return emitted


async def sweep_forever() -> None:
    """Run each blocking sweep on the DB executor for the serving app's lifetime.

    A service without the MCP capture key (backend-listen) cannot deliver a snapshot: its
    sweep only claimed and re-queued the shared dirty set, delaying the services that can,
    and logged two warnings per entry per sweep (SCA-3664). It stands down instead;
    setting POSTHOG_EVENTS_API_KEY there turns the sweep back on.
    """
    if get_server_posthog_client(MCP_DAILY_ACTIVITY) is None:
        logger.warning('event=mcp_daily_rollup outcome=sweep_off reason=config_incomplete')
        return
    while True:
        try:
            await run_blocking(db_executor, flush_due, emit_product_event)
        except Exception:  # noqa: BLE001 - keep the managed task alive for the next sweep
            record_rollup_degradation('sweep_executor', 'retry', 'unavailable')
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)
