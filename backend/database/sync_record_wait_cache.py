"""Short Redis memos of registered-record custody waits.

Owns one bounded Redis key per (uid, conversation) whose record is still
waiting on an owner reservation. A repeat upload for that conversation
inside the window repeats the wait before any file save, archive or decode, so a hot
client loop costs almost nothing. It never pauses the account and never
releases audio: a hit only repeats a 503 that keeps local audio. Redis errors
fail open to the full check (a pure cache miss, no mode change).

Coverage waits use a separate hashed (owner, conversation, WAL identity, record
jobs) key. Only a completed negative comparison writes it, once per its own
bounded TTL; coverage hits never refresh expiry or affect other WALs.

Deterministic decode failures use a third key derived from the same upload
identity. Only a closed set of uploaded-bytes faults writes it, and the answer
stays the existing retryable 503, so no client-visible behaviour changes.
"""

import hashlib
import json
import secrets
import time
from collections import Counter

from typing import Optional

from config.batch_pipeline_coverage_wait import coverage_wait_ttl_seconds
from config.batch_pipeline_refused_speech import GO_ENDS_AT, GO_MIN_ACCOUNTS, MAX_DAILY_SAMPLES
from database.redis_connection import create_bounded_redis_client
from utils.observability.fallback import record_fallback
from database.redis_db import delete_generic_cache, get_generic_cache, set_generic_cache

RECORD_WAIT_CACHE_SECONDS = 30
# Isolate long-lived entries from older revisions sharing Redis.
_COVERAGE_WAIT_PREFIX = 'sync:record_coverage_wait:v2:'
# A deterministic decode failure is a property of the same uploaded bytes. It
# cannot become decodable by retrying, so a repeat inside the window must not
# pay the decode or the staging again. The answer stays a retryable 503: the
# phone keeps custody exactly as it does today.
DECODE_FAILURE_CACHE_SECONDS = 300


def _path(uid: str, conversation_id: str) -> str:
    return f'sync:record_wait:v1:{uid}:{conversation_id}'


def remember_record_wait(uid: str, conversation_id: str, reason: str) -> None:
    set_generic_cache(_path(uid, conversation_id), {'reason': reason}, RECORD_WAIT_CACHE_SECONDS)


def cached_record_wait(uid: str, conversation_id: str) -> Optional[str]:
    cached = get_generic_cache(_path(uid, conversation_id))
    reason = cached.get('reason') if isinstance(cached, dict) else None
    return reason if isinstance(reason, str) else None


def forget_record_wait(uid: str, conversation_id: str) -> None:
    delete_generic_cache(_path(uid, conversation_id))


_MARKER_TIMEOUT_SECONDS = 0.5
_marker_redis = None


def _marker_client():
    """A bounded client: a stalled Redis cannot hold the upload past its 503."""
    global _marker_redis
    if _marker_redis is None:
        _marker_redis = create_bounded_redis_client(_MARKER_TIMEOUT_SECONDS)
    return _marker_redis


def claim_gap_fill_marker(record_key: str, wal_key: str, ttl: int) -> bool:
    """First claim of a (record, WAL) gap fill inside ``ttl``; False on a repeat.

    Keys are one-way hashes, never a uid or conversation id. A Redis error
    counts as no marker: the gap-fill write is create-only, so a repeat that
    gets through is a no-op.
    """
    try:
        return bool(_marker_client().set(f'sync:record_gap_fill:v1:{record_key}:{wal_key}', '1', ex=ttl, nx=True))
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='gap_fill_marker',
            to_mode='create_only_write',
            reason='unavailable',
            outcome='degraded',
        )
        return True


def claim_late_rollover_files(file_ids: list[str], seconds: int = 180) -> bool:
    """Whether this request alone works on these exact files now. False when another one took any of them.

    A phone that gave up waiting may group the same files differently while the first request still runs. Afterwards
    Go's own log shows what was taken, so the claims only have to outlive one request and are never released.
    """
    client = _marker_client()
    with client.pipeline(transaction=False) as pipe:
        for file_id in file_ids:
            key = hashlib.sha256(file_id.encode()).hexdigest()
            pipe.set(f'sync:late_rollover:v1:{key}', '1', ex=seconds, nx=True)
        return all(pipe.execute())


def _late_rollover_account(uid: str) -> str:
    return 'sync:late_rollover:account:v1:' + hashlib.sha256(uid.encode()).hexdigest()


def claim_late_rollover_account(uid: str, seconds: int = 120) -> str | None:
    """A token when no other late upload of this account is being worked on, else None. Release it with the token."""
    token = secrets.token_hex(8)
    return token if _marker_client().set(_late_rollover_account(uid), token, ex=seconds, nx=True) else None


def release_late_rollover_account(uid: str, token: str) -> None:
    """Never raises: the answer is already decided, and a claim that stays ends by itself."""
    try:
        client, key = _marker_client(), _late_rollover_account(uid)
        if client.get(key) in (token, token.encode()):
            client.delete(key)
    except Exception:
        pass


def claim_refused_speech_marker(content_id: str) -> bool | None:
    """First measurement of one refused upload (SCA-9435). Without Redis it cannot count once, so it does not count.

    None: the day is full. The marker is dropped, so a retry on another day may be measured.
    """
    key = hashlib.sha256(content_id.encode()).hexdigest()
    try:
        client = _marker_client()
        if not client.set(f'sync:refused_speech:v1:{key}', '1', ex=14 * 86400, nx=True):
            return False
        # Reserve a full sample before any Firestore read. Retries do not consume another slot.
        day = f'sync:refused_speech:count:{int(time.time()) // 86400}'
        with client.pipeline() as pipe:
            count, _ = pipe.incr(day).expire(day, 2 * 86400).execute()
        if count > MAX_DAILY_SAMPLES:
            client.delete(f'sync:refused_speech:v1:{key}')
            return None
        return True
    except Exception:
        return False


def claim_device_shadow_file(kind: str, file: str) -> str:
    """``first`` or ``repeat`` for one hashed file in 35 days, or ``-`` when Redis cannot say (SCA-9435)."""
    try:
        first = _marker_client().set(f'sync:device_shadow_file:v1:{kind}:{file}', '1', ex=35 * 86400, nx=True)
        return 'first' if first else 'repeat'
    except Exception:
        return '-'


def refused_speech_accounts(uid: str, phone_id: str, audio: float, speech: float, covered: bool | None) -> dict:
    """Add one sampled upload and at most every ten minutes return group totals.

    A new window keeps old measurements without a coverage verdict out. Unknown uploads never add
    account fields. Redis SETBIT records one sticky flag per verdict in a bounded bitmap, high bit
    first. A bucket collision can hide complete coverage, never turn a gap into complete coverage.
    """
    key, account = f'sync:refused_speech:accounts:v2:{phone_id}', hashlib.sha256(uid.encode()).hexdigest()
    verdicts = f'{key}:verdicts'
    # One byte per bucket (at most 1 MiB per group). A retry can only add a flag.
    flag = {True: 0, False: 1, None: 2}[covered]
    try:
        with _marker_client().pipeline() as pipe:
            if covered is not None:
                for kind, value in (('audio', audio), ('speech', speech)):
                    pipe.hincrbyfloat(f'{key}:{kind}', account, value).expireat(f'{key}:{kind}', GO_ENDS_AT)
            pipe.setbit(verdicts, int(account[:5], 16) * 8 + flag, 1).expireat(verdicts, GO_ENDS_AT)
            due = pipe.set(f'{key}:reported', '1', ex=600, nx=True).execute()[-1]
        if not due:
            return {}
        with _marker_client().pipeline() as pipe:
            pipe.hgetall(f'{key}:audio').hgetall(f'{key}:speech')
            held, spoken, flags = pipe.getrange(verdicts, 0, (1 << 20) - 1).execute()
        if len(held) < GO_MIN_ACCOUNTS or held.keys() != spoken.keys() or not flags:
            return {}
        # 0x80 means only fully covered uploads, 0x40 a gap, 0x20 an unknown outcome.
        observed = [flags[int(name[:5], 16)] for name in held]
        if any(not value & 0xC0 for value in observed):
            return {}
        buckets = Counter(flags)
        rows = [(float(value), float(spoken.get(name, 0))) for name, value in held.items()]
        total, count = sum(a for a, _ in rows), len(rows)
        share = sum(s for _, s in rows) / total
        spread = sum((s - share * a) ** 2 for a, s in rows)
        return dict(
            accounts=count,
            sampled_accounts=count + buckets[0x20],
            fully_covered_accounts=sum(value == 0x80 for value in observed),
            unknown_accounts=sum(n for value, n in buckets.items() if value & 0x20),
            speech_over_10s_accounts=sum(s > 10 for _, s in rows),
            audio_seconds=total,
            largest_share=max(a for a, _ in rows) / total,
            speech_share=share,
            error=(spread * count / (count - 1)) ** 0.5 / total,
        )
    except Exception:
        return {}


def cached_coverage_wait(key: str) -> bool:
    """A negative coverage result only; Redis expiry is the validity boundary."""
    try:
        return _marker_client().get(_COVERAGE_WAIT_PREFIX + key) in (b'1', '1')
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='coverage_wait_memo',
            to_mode='coverage_check',
            reason='unavailable',
            outcome='degraded',
        )
        return False


def coverage_wait_remaining_seconds(key: str) -> int:
    """One Redis read. A missing, unbounded or unavailable marker cannot defer audio."""
    try:
        return max(0, _marker_client().pttl(_COVERAGE_WAIT_PREFIX + key) // 1000)
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='coverage_wait_memo',
            to_mode='coverage_check',
            reason='unavailable',
            outcome='degraded',
        )
        return 0


def remember_coverage_wait(key: str) -> None:
    """Write at most once per TTL, including concurrent checks; never slide expiry."""
    try:
        _marker_client().set(_COVERAGE_WAIT_PREFIX + key, '1', ex=coverage_wait_ttl_seconds(), nx=True)
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='coverage_wait_memo',
            to_mode='coverage_check',
            reason='unavailable',
            outcome='degraded',
        )


def cached_decode_failure(key: str) -> bool:
    """True while this exact upload is known to be undecodable by this decoder."""
    try:
        return _marker_client().get(f'sync:decode_failure:v1:{key}') in (b'1', '1')
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='decode_failure_memo',
            to_mode='decode',
            reason='unavailable',
            outcome='degraded',
        )
        return False


def remember_decode_failure(key: str) -> None:
    """Write at most once per TTL; a repeat inside the window is a no-op."""
    try:
        _marker_client().set(f'sync:decode_failure:v1:{key}', '1', ex=DECODE_FAILURE_CACHE_SECONDS, nx=True)
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='decode_failure_memo',
            to_mode='decode',
            reason='unavailable',
            outcome='degraded',
        )


# Short-lived admission evidence, independent of the negative comparison memo.
# Keep the first server observation across rebundling, retries and rollout pauses.
_RECOVERY_EVIDENCE_SECONDS = 35 * 24 * 60 * 60


def _recovery_wait_key(device: str, target: str, content_id: str) -> str:
    scope = json.dumps([device, target, content_id], separators=(',', ':'))
    return 'sync:record_recovery_wait:v1:' + hashlib.sha256(scope.encode()).hexdigest()


def remember_recovery_waits(
    device: str, target: str, content_ids: list[str], seen_at: int, *, read_first: bool = False
) -> int | None:
    """When deciding expiry, require a bounded first observation for every file in the bundle."""
    try:
        with _marker_client().pipeline(transaction=False) as pipe:
            for content_id in content_ids:
                pipe.set(
                    _recovery_wait_key(device, target, content_id), seen_at, ex=_RECOVERY_EVIDENCE_SECONDS, nx=True
                )
            if read_first:
                for content_id in content_ids:
                    pipe.get(_recovery_wait_key(device, target, content_id))
            results = pipe.execute()
            if read_first:
                waits = [int(value) for value in results[len(content_ids) :]]
                if waits and all(0 < value <= seen_at for value in waits):
                    return min(waits)
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='coverage_recovery_evidence',
            to_mode='coverage_wait',
            reason='unavailable',
            outcome='degraded',
        )

    return None


def first_recovery_wait(device: str, target: str, content_id: str) -> int | None:
    try:
        first_wait = _marker_client().get(_recovery_wait_key(device, target, content_id))
        return int(first_wait) if first_wait is not None else None
    except Exception:
        record_fallback(
            component='sync_dispatch',
            from_mode='coverage_recovery_evidence',
            to_mode='coverage_wait',
            reason='unavailable',
            outcome='degraded',
        )
        return None
