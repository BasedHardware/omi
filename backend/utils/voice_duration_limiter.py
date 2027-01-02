"""
Voice-message audio-duration budget enforcement.

Shared rolling 24h budget across all three voice-message STT endpoints
(/v2/voice-message/transcribe, /v2/voice-message/transcribe-stream,
/v2/voice-messages) to prevent unbounded Deepgram cost.

Design:
- Single Redis sorted set per UID with minute-granularity buckets.
- Atomic Lua script: prune stale entries → sum consumed → reject or record.
- Fail-open on Redis errors (consistent with existing rate limiting).
- Separate namespace from fair_use.py DG budget (different purpose/scope).
- WebSocket PTT sessions atomically reserve up to MAX_SESSION_DURATION_S at
  connect (mode=2), then settle to actual duration at end (refund unused).
  Probe-only admission + recording at end is unsafe under concurrency.

Constants:
- MAX_SESSION_DURATION_S: 120 seconds per request/session.
- DAILY_BUDGET_MS: 7,200,000 ms (2 hours) per rolling 24h window.
"""

import logging
import time
import uuid
from typing import Any, Dict, Optional

import av

from database.redis_db import r

logger = logging.getLogger(__name__)

MAX_SESSION_DURATION_S = 120
DAILY_BUDGET_MS = 7_200_000
_WINDOW_S = 86400  # 24 hours in seconds

# ---------------------------------------------------------------------------
# Lua script: atomic consume-or-reject for the rolling-window duration budget.
#
# KEYS[1] = sorted-set key  (voice_duration:{uid})
# ARGV[1] = current timestamp (seconds, float)
# ARGV[2] = window size (seconds)
# ARGV[3] = budget limit (ms)
# ARGV[4] = duration to consume (ms)
# ARGV[5] = mode:
#   0 = consume-or-reject (REST)
#   1 = settle: the charge ARGV[6] becomes the duration, at its own time
#   2 = reserve-up-to (WS connect): consume min(request, remaining)
# ARGV[6] = charge id
#
# Returns:
#   mode 0/1: [allowed (0/1), used_ms, remaining_ms]
#   mode 2:   [allowed (0/1), reserved_ms, used_ms, remaining_ms]
#
# A charge is one member "timestamp_ms:duration_ms:charge_id" with score=timestamp.
# We use the score for range pruning and parse the member for summing.
# ---------------------------------------------------------------------------
_CONSUME_LUA_SRC = """
local key       = KEYS[1]
local now       = tonumber(ARGV[1])
local window    = tonumber(ARGV[2])
local budget    = tonumber(ARGV[3])
local request   = tonumber(ARGV[4])
local mode      = tonumber(ARGV[5] or 0)
local charge_id = ARGV[6]

local function charge(at, ms)
    redis.call('ZADD', key, at, tostring(math.floor(at * 1000)) .. ':' .. tostring(ms) .. ':' .. charge_id)
    -- Set TTL = window + 1h buffer so the key self-cleans
    redis.call('EXPIRE', key, window + 3600)
end

-- 1. Prune entries older than the rolling window
local cutoff = now - window
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)

-- 2. Sum consumed ms from remaining entries
local entries = redis.call('ZRANGE', key, 0, -1)
local used = 0
local at = now
for _, member in ipairs(entries) do
    local dur_str, id = string.match(member, '^[^:]*:([^:]*):?(.*)$')
    if mode == 1 and id == charge_id then
        at = tonumber(redis.call('ZSCORE', key, member))
        redis.call('ZREM', key, member)
    elseif dur_str then
        used = used + tonumber(dur_str)
    end
end

-- mode=1: always succeeds, may be repeated, and never outlives the charge it corrects.
if mode == 1 then
    if request > 0 then
        charge(at, request)
    end
    return {1, used + request, math.max(0, budget - used - request)}
end

-- mode=2: atomically reserve up to `request` ms from remaining budget.
-- Returns 4-tuple so the caller knows how much was reserved.
if mode == 2 then
    local remaining = math.max(0, budget - used)
    if remaining <= 0 then
        return {0, 0, used, 0}
    end
    local take = math.min(request, remaining)
    if take > 0 then
        charge(now, take)
    end
    return {1, take, used + take, math.max(0, budget - used - take)}
end

-- 3. Check budget (> so users can consume the full allowance)
if used + request > budget and request > 0 then
    return {0, used, math.max(0, budget - used)}
end
-- Probe-only (request==0): reject only when already over budget
if request == 0 and used > budget then
    return {0, used, 0}
end

-- 4. Record consumption (skip if request is zero — probe-only call).
if request ~= 0 then
    charge(now, request)
end

return {1, used + request, math.max(0, budget - used - request)}
"""

_consume_lua: Optional[Any] = None
try:
    _consume_lua = r.register_script(_CONSUME_LUA_SRC)
except Exception:
    logger.warning('voice_duration_limiter: failed to register Lua script (Redis unavailable?)')


def _budget_key(uid: str) -> str:
    return f'voice_duration:{uid}'


def try_consume_budget(uid: str, duration_ms: int, charge_id: Optional[str] = None) -> tuple[bool, int, int]:
    """Atomically try to consume duration_ms from the user's rolling 24h budget.

    Args:
        uid: User ID.
        duration_ms: Duration to consume in milliseconds.
        charge_id: Unique; settle_reserved_duration() finds the charge by it.

    Returns:
        (allowed, used_ms, remaining_ms).
        On Redis error: (True, 0, DAILY_BUDGET_MS) — fail-open.
    """
    if duration_ms < 0:
        return True, 0, DAILY_BUDGET_MS

    if _consume_lua is None:
        return True, 0, DAILY_BUDGET_MS

    try:
        result = _consume_lua(
            keys=[_budget_key(uid)],
            args=[time.time(), _WINDOW_S, DAILY_BUDGET_MS, duration_ms, 0, charge_id or uuid.uuid4().hex],
        )
        allowed = bool(result[0])
        used_ms = int(result[1])
        remaining_ms = int(result[2])
        return allowed, used_ms, remaining_ms
    except Exception as e:
        logger.error(f'voice_duration_limiter: Redis error for uid={uid}: {e}')
        return True, 0, DAILY_BUDGET_MS


def check_budget(uid: str) -> tuple[bool, int, int]:
    """Check remaining budget without consuming.

    Returns:
        (has_budget, used_ms, remaining_ms).
        On Redis error: (True, 0, DAILY_BUDGET_MS) — fail-open.
    """
    return try_consume_budget(uid, 0)


def try_reserve_session_budget(uid: str, max_ms: int, charge_id: Optional[str] = None) -> tuple[bool, int, int, int]:
    """Atomically reserve up to max_ms of remaining budget for a WS session.

    Unlike try_consume_budget (all-or-nothing), this consumes min(max_ms, remaining)
    when any budget remains, so two concurrent PTT streams cannot both admit the
    same remaining slice.

    Returns:
        (allowed, reserved_ms, used_ms, remaining_ms).
        On Redis error: (True, 0, 0, DAILY_BUDGET_MS) — fail-open (no reservation).
    """
    if max_ms <= 0:
        return False, 0, 0, 0

    if _consume_lua is None:
        return True, 0, 0, DAILY_BUDGET_MS

    try:
        result = _consume_lua(
            keys=[_budget_key(uid)],
            args=[time.time(), _WINDOW_S, DAILY_BUDGET_MS, max_ms, 2, charge_id or uuid.uuid4().hex],
        )
        allowed = bool(result[0])
        reserved_ms = int(result[1])
        used_ms = int(result[2])
        remaining_ms = int(result[3])
        return allowed, reserved_ms, used_ms, remaining_ms
    except Exception as e:
        logger.error(f'voice_duration_limiter: Redis error reserving budget for uid={uid}: {e}')
        return True, 0, 0, DAILY_BUDGET_MS


def settle_reserved_duration(uid: str, charge_id: str, actual_ms: int) -> None:
    """Set the charge to what was really used; 0 gives all of it back. Safe to repeat.

    It keeps the time of the charge, so a refund never outlives what it gives back. A charge that Redis did not take is
    recorded now, and there is nothing to give back for it.
    """
    if _consume_lua is None:
        return
    try:
        _consume_lua(
            keys=[_budget_key(uid)],
            args=[time.time(), _WINDOW_S, DAILY_BUDGET_MS, max(0, actual_ms), 1, charge_id],
        )
    except Exception as e:
        logger.error(f'voice_duration_limiter: Redis error settling a charge for uid={uid}: {e}')


def get_budget_status(uid: str) -> Dict[str, Any]:
    """Get the current budget status for a user.

    Returns dict with: daily_limit_ms, used_ms, remaining_ms, exhausted.
    """
    has_budget, used_ms, remaining_ms = check_budget(uid)
    return {
        'daily_limit_ms': DAILY_BUDGET_MS,
        'used_ms': used_ms,
        'remaining_ms': remaining_ms,
        'exhausted': not has_budget,
    }


def compute_pcm_duration_ms(byte_length: int, sample_rate: int, channels: int) -> int:
    """Compute audio duration in milliseconds from PCM byte length.

    PCM 16-bit: bytes = samples * channels * 2
    duration_s = samples / sample_rate = bytes / (sample_rate * channels * 2)
    """
    bytes_per_second = sample_rate * channels * 2
    if bytes_per_second <= 0:
        return 0
    return int((byte_length / bytes_per_second) * 1000)


def compute_max_pcm_bytes(sample_rate: int, channels: int, max_duration_s: int = MAX_SESSION_DURATION_S) -> int:
    """Compute maximum PCM byte size for a given duration.

    Returns the byte limit that corresponds to max_duration_s at the given format.
    """
    return sample_rate * channels * 2 * max_duration_s


def read_wav_duration_ms(file_path: str) -> int | None:
    """Read audio duration using PyAV (FFmpeg).

    Returns duration in milliseconds, or None if the file cannot be read
    or has an invalid/unsupported format.
    """
    try:
        with av.open(file_path) as container:
            if not container.streams.audio:
                return None
            stream = container.streams.audio[0]
            # Prefer container-level duration; fall back to stream-level
            if container.duration is not None:
                duration_s = float(container.duration) / getattr(av, 'time_base', 1_000_000)
            elif stream.duration is not None and stream.time_base is not None:
                duration_s = float(stream.duration * stream.time_base)
            else:
                # Browsers stream WebM without a stated length: the last packet's end is the length.
                duration_s = max(
                    (
                        float((packet.pts + (packet.duration or 0)) * packet.time_base)
                        for packet in container.demux(stream)
                        if packet.pts is not None
                    ),
                    default=0.0,
                )
            if duration_s <= 0:
                return None
            return int(duration_s * 1000)
    except Exception as e:
        logger.warning(f'voice_duration_limiter: failed to read audio duration from {file_path}: {e}')
        return None
