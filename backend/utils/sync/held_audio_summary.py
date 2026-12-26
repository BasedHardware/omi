"""Held-audio totals for clients. The dispatch flag off reads nothing and adds no field."""

import asyncio
import base64
from datetime import datetime, timezone
import hashlib
import json
import logging
import time
from typing import Any
import uuid

from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError
from google.cloud import firestore

from config.policy.kill_switches import kill_switch
from config.stt_cap_dispatch import any_execution_admission_enabled as enabled, execution_admission_enabled
from database import batch_pipeline_admission_view as batch_view
from database import redis_db
from database.firestore_read_scope import request_read_budget
from models.users import HeldAudioRecording, HeldAudioSummary
from utils.executors import postprocess_executor, run_blocking
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudgetExhausted
from utils.stt_cap_dispatch import funded_allowance
from utils.sync.cap_hold import holds, whole_seconds, ensure_summary, remaining_seconds
from utils.sync.stage import InvalidSyncStage, current_stage

logger = logging.getLogger(__name__)

# Newest-first page. The exact total lives on the summary doc, not this page.
LIST_LIMIT = 20

# Batch units parked behind the monthly allowance (``allowance_held``) are a second store of held
# audio. The app's waiting row reads this summary, so an owner at the plan limit sees them too.
BATCH_HELD_SWITCH = 'BATCH_ALLOWANCE_HELD_SUMMARY_ENABLED'
BATCH_HELD_EXHAUSTED = 'plan_allowance_exhausted'
# Indexed exact aggregation: paginated over (state, owner_key, capture_at, segment_id) under a
# bounded request-awaited window outside the critical subscription read and cached 15 min in Redis.
BATCH_HELD_PAGE_LIMIT = 250
BATCH_HELD_MAX_PAGES = 40
# Units this close are one stretch of recording in the waiting rows.
BATCH_HELD_GAP_SECONDS = 30 * 60
BATCH_HELD_READ_SECONDS = 3.0
BATCH_HELD_REQUEST_WAIT_SECONDS = 2.0
BATCH_HELD_CACHE_SECONDS = 900
BATCH_HELD_REFRESH_LOCK_SECONDS = 30


def next_utc_month_start(now: datetime | None = None) -> int:
    """00:00 UTC on the 1st. The transcription minute counter and the ladder budget both roll here."""
    moment = now or datetime.now(timezone.utc)
    year = moment.year + (1 if moment.month == 12 else 0)
    month = 1 if moment.month == 12 else moment.month + 1
    return int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp())


def plan_reset_at(subscription: Any = None, now: datetime | None = None) -> int:
    """When this account's transcription limit next reopens, computed on the server.

    Hourly usage is aggregated by UTC year and month, and the ladder budget uses
    the same boundary. A legacy Plus Stripe ``current_period_end`` can fall on
    any day, but that renewal does not reopen the minute counter, so promising
    it would transcribe before the date. The client displays this instant and
    does not compute a month boundary itself.
    """
    del subscription
    return next_utc_month_start(now)


def _load_summary(uid: str) -> dict:
    return ensure_summary(uid)


def _load_rows(uid: str) -> list[dict]:
    loaded = []
    query = (
        holds(uid)
        .where('state', 'in', ['held', 'retained'])
        .order_by('listed_at', direction=firestore.Query.DESCENDING)
        .limit(LIST_LIMIT)
    )
    for snap in query.stream():
        data = snap.to_dict() or {}
        seconds = whole_seconds(remaining_seconds(data))
        if seconds <= 0:
            continue
        started = whole_seconds(data.get('started_at') or data.get('created_at'))
        if started <= 0:
            continue
        loaded.append({'id': snap.id, 'started_at': started, 'seconds': seconds})
    return loaded


def _recordings(rows: list[dict]) -> list[HeldAudioRecording]:
    recordings = [
        HeldAudioRecording(id=row['id'], started_at=int(row['started_at']), seconds=int(row['seconds']))
        for row in rows
        if int(row.get('seconds') or 0) > 0 and int(row.get('started_at') or 0) > 0
    ]
    recordings.sort(key=lambda row: row.started_at, reverse=True)
    return recordings


def client_held_audio(
    uid: str,
    *,
    allowance: Any | None = None,
    rows: list[dict] | None = None,
    summary: dict | None = None,
    subscription: Any = None,
    now: datetime | None = None,
) -> HeldAudioSummary | None:
    """None when dispatch enforcement is off, or when nothing is held and live capture is still funded.

    The allowance is the one the subscription endpoint already resolved. This
    function does not call ``funded_allowance`` when that object is passed.
    With the flag on and a positive summary count, the reads are the summary
    document plus one ordered query of at most ``LIST_LIMIT`` holds.
    """
    if not enabled(uid):
        return None
    if allowance is None:
        allowance = funded_allowance(uid)
    retain_live = execution_admission_enabled(uid, 'live') and not getattr(allowance, 'managed', True)
    injected_rows = rows is not None
    total = 0
    count = 0
    if summary is None and not injected_rows:
        summary = _load_summary(uid)
    if summary is not None:
        total = whole_seconds(summary.get('seconds'))
        count = summary.get('count') or 0
        count = int(count) if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
        if rows is None and count > 0:
            rows = _load_rows(uid)
    recordings = _recordings(rows or [])
    if summary is None:
        total = sum(row.seconds for row in recordings)
        count = len(recordings)
    if not retain_live and total <= 0:
        return None
    return HeldAudioSummary(
        seconds=total,
        reset_at=plan_reset_at(subscription, now),
        retain_live=retain_live,
        state='paused' if retain_live else 'recovering',
        count=count,
        recordings=recordings[:LIST_LIMIT],
    )


def attach_subscription_held_audio(response: Any, uid: str, allowance: Any, subscription: Any = None) -> None:
    """Attach the summary without starting recovery. No-op, and no field, when dispatch enforcement is off."""
    if not enabled(uid):
        return
    response.held_audio = client_held_audio(uid, allowance=allowance, subscription=subscription)


def _positive(value: Any) -> float | None:
    """The value as a float when it is a real number above zero, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return float(value)


def batch_held_totals(units: list[dict], held_count: int | None = None) -> dict:
    """Exact non-overlapping stretches of recording from held units: ``{seconds, count, recordings}``.

    Overlapping capture windows are merged before summing so duplicate chunks (e.g. live + sync
    overlap or retries) never double-count. Disjoint intervals within ``BATCH_HELD_GAP_SECONDS``
    form one stretch. No extrapolation is performed (``held_count`` is accepted for caller
    compatibility only): totals never overstate the actual non-overlapping audio held.
    """
    del held_count
    spans: list[tuple[float, float]] = []
    for unit in units:
        start, seconds = _positive(unit.get('capture_at')), _positive(unit.get('duration_seconds'))
        if start is not None and seconds is not None:
            spans.append((start, start + seconds))
    if not spans:
        return {'seconds': 0, 'count': 0, 'recordings': []}
    spans.sort()
    merged: list[tuple[float, float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    # (started_at, ends_at, non-overlapping seconds)
    stretches: list[tuple[float, float, float]] = []
    for start, end in merged:
        duration = end - start
        if stretches and start - stretches[-1][1] <= BATCH_HELD_GAP_SECONDS:
            prev_start, prev_end, prev_seen = stretches[-1]
            stretches[-1] = (prev_start, max(prev_end, end), prev_seen + duration)
        else:
            stretches.append((start, end, duration))
    sized = [(int(start), whole_seconds(seen)) for start, _, seen in stretches]
    rows = [
        {'id': f'held-{start}', 'started_at': start, 'seconds': seconds}
        for start, seconds in sorted(sized, reverse=True)
        if seconds > 0
    ]
    total = sum(seconds for _, seconds in sized if seconds > 0)
    return {'seconds': total, 'count': len(rows), 'recordings': rows[:LIST_LIMIT]}


_PUBLISH_IF_OWNED_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "redis.call('set', KEYS[2], ARGV[2], 'EX', tonumber(ARGV[3])) "
    "redis.call('del', KEYS[1]) "
    "return 1 "
    "end return 0"
)


def _remaining_rpc_timeout(deadline_mono: float | None, default_timeout: float) -> float | None:
    if deadline_mono is None:
        return default_timeout
    remaining = deadline_mono - time.monotonic()
    if remaining <= 0:
        return None
    return min(default_timeout, remaining)


def _read_batch_held(uid: str, *, deadline_mono: float | None = None) -> dict | None:
    """Exact non-overlapping totals on proven exhaustion within ``deadline_mono``, else None."""
    stage = current_stage()
    if stage not in {'prod', 'dev'}:
        return {'seconds': 0, 'count': 0, 'recordings': []}
    # Like the conversation admission view: the batch store's dependencies load only for an owner at the limit.
    from database.batch_pipeline_store import FirestoreStore

    rpc_timeout = _remaining_rpc_timeout(deadline_mono, BATCH_HELD_READ_SECONDS)
    if rpc_timeout is None:
        record_fallback(
            component='firestore_read',
            from_mode='batch_held_audio_summary',
            to_mode='omitted',
            reason='timeout',
            outcome='degraded',
            log=logger,
        )
        return None

    store = FirestoreStore(f'batch_pipeline_{stage}')
    owner_key = hashlib.sha256(uid.encode()).hexdigest()
    held_count = batch_view.read_held_unit_count(store, owner_key, timeout=rpc_timeout)
    if held_count <= 0:
        return {'seconds': 0, 'count': 0, 'recordings': []}
    if held_count > BATCH_HELD_MAX_PAGES * BATCH_HELD_PAGE_LIMIT:
        record_fallback(
            component='firestore_read',
            from_mode='batch_held_audio_summary',
            to_mode='omitted',
            reason='quota',
            outcome='degraded',
            log=logger,
        )
        return None
    units: list[dict[str, Any]] = []
    after: tuple[float, str] | None = None
    for _ in range(BATCH_HELD_MAX_PAGES):
        rpc_timeout = _remaining_rpc_timeout(deadline_mono, BATCH_HELD_READ_SECONDS)
        if rpc_timeout is None:
            record_fallback(
                component='firestore_read',
                from_mode='batch_held_audio_summary',
                to_mode='omitted',
                reason='timeout',
                outcome='degraded',
                log=logger,
            )
            return None
        page = batch_view.read_held_units(
            store,
            owner_key,
            limit=BATCH_HELD_PAGE_LIMIT,
            timeout=rpc_timeout,
            after=after,
        )
        if not page:
            return batch_held_totals(units)
        units.extend(page)
        if len(page) < BATCH_HELD_PAGE_LIMIT:
            return batch_held_totals(units)
        last = page[-1]
        capture_at = _positive(last.get('capture_at'))
        segment_id = last.get('segment_id')
        if capture_at is None or not isinstance(segment_id, str) or not segment_id:
            record_fallback(
                component='firestore_read',
                from_mode='batch_held_audio_summary',
                to_mode='omitted',
                reason='malformed',
                outcome='degraded',
                log=logger,
            )
            return None
        next_after = (capture_at, segment_id)
        if next_after == after:
            record_fallback(
                component='firestore_read',
                from_mode='batch_held_audio_summary',
                to_mode='omitted',
                reason='malformed',
                outcome='degraded',
                log=logger,
            )
            return None
        after = next_after
    # Loop exhausted BATCH_HELD_MAX_PAGES full pages without proving exhaustion: never publish partial totals.
    record_fallback(
        component='firestore_read',
        from_mode='batch_held_audio_summary',
        to_mode='omitted',
        reason='quota',
        outcome='degraded',
        log=logger,
    )
    return None


def _lease_key(uid: str) -> str:
    return f'batch_held_audio_refresh:{uid}'


def _summary_cache_path(uid: str) -> str:
    return f'batch_held_audio_summary:{uid}'


def _summary_redis_key(uid: str) -> str:
    encoded = base64.b64encode(_summary_cache_path(uid).encode('utf-8')).decode('utf-8')
    return f'cache:{encoded}'


def _claim_batch_held_refresh(uid: str, lease_token: str) -> bool:
    """Single-flight fenced lease across workers so cold subscription GETs never stampede Firestore."""
    try:
        return bool(
            redis_db.request_deadline_redis_client().set(
                _lease_key(uid),
                lease_token,
                nx=True,
                ex=BATCH_HELD_REFRESH_LOCK_SECONDS,
            )
        )
    except Exception:  # noqa: BLE001 - fail closed when Redis is unavailable
        return False


def _publish_batch_held_if_owned(uid: str, lease_token: str, totals: dict) -> bool:
    """Atomically verify lease ownership, publish serialized totals with TTL, and release the lease."""
    payload = json.dumps(totals, default=str)
    try:
        client = redis_db.request_deadline_redis_client()
        return bool(
            client.eval(
                _PUBLISH_IF_OWNED_LUA,
                2,
                _lease_key(uid),
                _summary_redis_key(uid),
                lease_token,
                payload,
                str(BATCH_HELD_CACHE_SECONDS),
            )
        )
    except Exception:  # noqa: BLE001 - fail closed; lease TTL still expires automatically
        return False


def _refresh_batch_held_audio(
    uid: str,
    *,
    deadline_mono: float | None = None,
    lease_token: str | None = None,
) -> dict | None:
    """Compute exact held-audio totals detached from request_read_budget and store them in Redis."""
    token = request_read_budget.set(None)
    try:
        if deadline_mono is None:
            totals = _read_batch_held(uid)
        else:
            totals = _read_batch_held(uid, deadline_mono=deadline_mono)
    except (GoogleAPICallError, InvalidSyncStage, ListReadBudgetExhausted) as exc:
        record_fallback(
            component='firestore_read',
            from_mode='batch_held_audio_summary',
            to_mode='omitted',
            reason='timeout' if isinstance(exc, (DeadlineExceeded, ListReadBudgetExhausted)) else 'unavailable',
            outcome='degraded',
            log=logger,
        )
        return None
    finally:
        request_read_budget.reset(token)
    if totals is None:
        return None
    if deadline_mono is not None and time.monotonic() > deadline_mono:
        record_fallback(
            component='firestore_read',
            from_mode='batch_held_audio_summary',
            to_mode='omitted',
            reason='timeout',
            outcome='degraded',
            log=logger,
        )
        return None
    if lease_token is not None:
        if not _publish_batch_held_if_owned(uid, lease_token, totals):
            return None
        return totals
    redis_db.set_generic_cache(_summary_cache_path(uid), totals, BATCH_HELD_CACHE_SECONDS)
    return totals


def _valid_cached_batch_held(uid: str) -> dict | None:
    cached = redis_db.get_generic_cache(f'batch_held_audio_summary:{uid}')
    if isinstance(cached, dict) and isinstance(cached.get('recordings'), list):
        return cached
    return None


def _nonempty_batch_held(totals: dict | None) -> dict | None:
    if totals is None:
        return None
    return totals if whole_seconds(totals.get('seconds')) > 0 and totals.get('recordings') else None


def _load_or_refresh_batch_held_audio(uid: str, deadline_mono: float) -> dict | None:
    """Bounded worker entrypoint: performs sync Redis read, fenced lease claim, and indexed scan off the loop."""
    cached = _valid_cached_batch_held(uid)
    if cached is not None:
        return cached
    if time.monotonic() >= deadline_mono:
        return None
    lease_token = uuid.uuid4().hex
    if not _claim_batch_held_refresh(uid, lease_token):
        return None
    return _refresh_batch_held_audio(uid, deadline_mono=deadline_mono, lease_token=lease_token)


def batch_held_audio(uid: str, allowance: Any) -> dict | None:
    """Cached exact held batch audio for an owner at the plan's monthly limit, else None. Never raises."""
    if not kill_switch(BATCH_HELD_SWITCH, log=False):
        return None
    if getattr(allowance, 'managed', True) or getattr(allowance, 'reason', None) != BATCH_HELD_EXHAUSTED:
        return None
    return _nonempty_batch_held(_valid_cached_batch_held(uid))


def _merge_batch_held(response: Any, totals: dict | None, subscription: Any = None) -> None:
    usable = _nonempty_batch_held(totals)
    if usable is None:
        return
    current = response.held_audio
    recordings = [*(current.recordings if current else []), *_recordings(usable['recordings'])]
    recordings.sort(key=lambda row: row.started_at, reverse=True)
    response.held_audio = HeldAudioSummary(
        seconds=(current.seconds if current else 0) + whole_seconds(usable['seconds']),
        reset_at=current.reset_at if current else plan_reset_at(subscription),
        retain_live=current.retain_live if current else False,
        state=current.state if current else 'paused',
        count=(current.count if current else 0) + int(usable['count']),
        recordings=recordings[:LIST_LIMIT],
    )


def attach_batch_held_audio(response: Any, uid: str, allowance: Any, subscription: Any = None) -> None:
    """Attach cached allowance-held batch audio to ``held_audio`` synchronously without Firestore IO."""
    _merge_batch_held(response, batch_held_audio(uid, allowance), subscription)


async def attach_batch_held_audio_async(
    response: Any,
    uid: str,
    allowance: Any,
    subscription: Any = None,
    *,
    max_wait_seconds: float | None = None,
) -> None:
    """Attach exact allowance-held batch audio outside the critical subscription read budget.

    Offloads both the Redis lookup/lease and any cold indexed scan to ``postprocess_executor``
    under one shared monotonic deadline (capped at ``BATCH_HELD_REQUEST_WAIT_SECONDS``), so the
    event loop never blocks on sync Redis, the worker stops issuing pages once the deadline passes,
    and ownership-fenced lease release/publish prevents a late worker from clobbering newer state.
    """
    if not kill_switch(BATCH_HELD_SWITCH, log=False):
        return
    if getattr(allowance, 'managed', True) or getattr(allowance, 'reason', None) != BATCH_HELD_EXHAUSTED:
        return
    wait_limit = BATCH_HELD_REQUEST_WAIT_SECONDS
    if max_wait_seconds is not None:
        wait_limit = min(wait_limit, max(0.0, max_wait_seconds))
    if wait_limit <= 0:
        return
    deadline_mono = time.monotonic() + wait_limit
    try:
        totals = await asyncio.wait_for(
            run_blocking(postprocess_executor, _load_or_refresh_batch_held_audio, uid, deadline_mono),
            timeout=wait_limit,
        )
    except TimeoutError:
        record_fallback(
            component='firestore_read',
            from_mode='batch_held_audio_summary',
            to_mode='omitted',
            reason='timeout',
            outcome='degraded',
            log=logger,
        )
        return
    except RuntimeError:
        return
    _merge_batch_held(response, totals, subscription)


async def attach_subscription_batch_held_audio(
    response: Any,
    uid: str,
    already_read: dict[str, Any],
    budget: Any,
) -> None:
    """Attach optional batch held-audio summary on GET /v1/users/me/subscription using remaining budget."""
    await attach_batch_held_audio_async(
        response,
        uid,
        already_read.get('allowance'),
        already_read.get('subscription'),
        max_wait_seconds=getattr(budget, 'remaining_seconds', None),
    )
