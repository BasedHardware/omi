"""Fleet admission for paid prerecorded STT. Activation requires a coordinated sender epoch.

Redis holds one expiring policy per provider, one combined rolling spend ledger and
single-use tickets. Never refund an uncertain send. The ledger outlives policy changes.
"""

import math
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

import httpx
from prometheus_client import Gauge

from config.batch_pipeline_vendor_health import settings
from utils.stt.server_text_send import SourceUnavailable
from utils.stt.vendor_guard import QUOTA_HTTP_STATUSES

MAXIMUM = {'modulate': 64, 'soniox': 20}
PIECE_BYTES = 64 * 1024  # The most sound that leaves after one check.
DAY_MICROS = 100_000_000
UNBILLED_STATUSES = QUOTA_HTTP_STATUSES | {429}
NEVER_CONNECTED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
PREFIX = 'vh:v1:paid:'
CAP = Gauge('omi_batch_pipeline_vendor_effective_slots', 'Effective paid slot limit', ['provider'])
DEMAND = Gauge('omi_batch_pipeline_vendor_capture_rate', 'Captured audio seconds per second')
CEILING = Gauge('omi_batch_pipeline_vendor_ceiling_slots', 'Upper slot limit', ['provider', 'bound'])


def epoch():
    return settings().admission_epoch


def rank(job):
    if job.get('native_finish_identity'):
        return 0
    return 1 if job.get('priority') == 0 else 2


@dataclass(frozen=True)
class Controller:
    slots: int = 0
    direction: int = 0

    def tick(self, target, ceiling, *, stopped=False, pushback=False):
        """One minute, using the trailing 15-minute rate. Hard reductions precede smoothing."""
        if stopped or ceiling <= 0:
            return Controller()
        if pushback:
            return Controller(min(ceiling, self.slots // 2))
        if self.slots > ceiling:
            return Controller(ceiling)
        gap = min(target, ceiling) - self.slots
        if gap == 0:
            return Controller(self.slots)
        step = 1 if gap > 0 else -1
        streak = self.direction + step if self.direction * step > 0 else step
        return Controller(self.slots + step) if abs(streak) >= 3 else Controller(self.slots, streak)


def target_slots(service, capture_rate, per_unit, floor, quota, spend_slots):
    ceiling = min(MAXIMUM[service], math.floor(quota * 0.8), spend_slots)
    return min(ceiling, max(floor, math.ceil(capture_rate * per_unit))), ceiling


# The slot Lua script also checks renewals/adoption. Never let a pump lease bypass
# a reduced limit. Backlog yields a slot to fresh, fresh yields one to Finish.
SLOT_GATE = """
local policy = KEYS[2]
local now = tonumber(redis.call('TIME')[1])
if redis.call('HGET', policy, 'epoch') ~= ARGV[9]
    or tonumber(redis.call('HGET', policy, 'until')) <= now
    or redis.call('EXISTS', policy .. ':funds') == 1 then return false end
local cap = math.min(tonumber(ARGV[3]), tonumber(redis.call('HGET', policy, 'slots')), tonumber(ARGV[11]))
local rank = tonumber(ARGV[10])
local reserved = tonumber(redis.call('HGET', policy, 'finish'))
if rank > 0 then cap = math.max(0, cap - reserved) end
if rank == 2 then cap = math.max(0, cap - 1) end
if ARGV[8] == '1' then cap = math.min(cap, 1) end
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
local held = redis.call('ZSCORE', KEYS[1], ARGV[4])
if redis.call('ZCARD', KEYS[1]) + (held and 0 or 1) > cap then return false end
ARGV[1] = now
ARGV[2] = now + 600
"""

# Extend the existing audio-cap script after its checks and before its increments.
# Integer microdollars rounded up per send. Retain the boundary minute and one
# extra minute for the single-use ticket, so even a late POST is covered.
SPEND_GATE = """
local ledger, policy, ticket = KEYS[5], KEYS[6], KEYS[7]
local now = tonumber(redis.call('TIME')[1])
if math.floor(now/3600) ~= tonumber(ARGV[7])
    or redis.call('HGET', policy, 'epoch') ~= ARGV[8]
    or tonumber(redis.call('HGET', policy, 'until')) <= now
    or tonumber(redis.call('HGET', policy, 'slots')) <= 0
    or redis.call('EXISTS', policy .. ':funds') == 1
    or redis.call('EXISTS', ticket) == 1 then return 0 end
local rate = tonumber(redis.call('HGET', policy, 'micros_per_hour'))
local budget = math.min(100000000, tonumber(redis.call('HGET', policy, 'daily_micros')))
if not rate or rate <= 0 or cost <= 0 or budget <= 0 then return 0 end
local charge = math.ceil(cost * rate / 3600)
local minute = math.floor(now/60)
local cached = redis.call('HMGET', ledger, 'minute', 'hourly', 'daily')
local hourly, daily = tonumber(cached[2] or ''), tonumber(cached[3] or '')
if tonumber(cached[1] or '') ~= minute or not hourly or not daily then
    -- Rebuild incomplete totals from the retained buckets, never assume zero spend.
    hourly, daily = 0, 0
    local entries = redis.call('HGETALL', ledger)
    for i = 1, #entries, 2 do
        local bucket = tonumber(entries[i])
        if bucket then
            if bucket < minute - 1441 then
                redis.call('HDEL', ledger, entries[i])
            else
                daily = daily + tonumber(entries[i+1])
                if bucket >= minute - 61 then hourly = hourly + tonumber(entries[i+1]) end
            end
        end
    end
end
if (hourly + charge) * 24 > budget or daily + charge > budget then return 0 end
redis.call('HINCRBY', ledger, minute, charge)
redis.call('HSET', ledger, 'minute', minute, 'hourly', hourly+charge, 'daily', daily+charge)
redis.call('SET', ticket, cost, 'EX', 60)
"""

_CONSUME = """
local now = tonumber(redis.call('TIME')[1])
if redis.call('HGET', KEYS[1], 'epoch') ~= ARGV[1]
    or tonumber(redis.call('HGET', KEYS[1], 'until')) <= now
    or tonumber(redis.call('HGET', KEYS[1], 'slots')) <= 0
    or redis.call('EXISTS', KEYS[1] .. ':funds') == 1 then return 0 end
local cost = tonumber(redis.call('GET', KEYS[2]) or '')
if not cost or cost < tonumber(ARGV[2]) then return 0 end
redis.call('SET', KEYS[2], '0', 'EX', 90000)
return 1
"""


def policy_key(service):
    return PREFIX + service


def ticket_key(service, token):
    return PREFIX + service + ':ticket:' + token


_dispatch_check: ContextVar[Any] = ContextVar('batch_stt_dispatch_check', default=None)
_attempt = ContextVar('paid_vendor_attempt', default=None)


@contextmanager
def attempt(token, *, dispatch_check=None):
    check = _dispatch_check.set(dispatch_check)
    reset = _attempt.set(token)
    try:
        yield
    finally:
        _attempt.reset(reset)
        _dispatch_check.reset(check)


class AdmissionRefused(RuntimeError):
    """No HTTP submission was made."""


class StopSending(threading.Event):
    """A question somebody waits for, and the dispatch check for its sound.

    Once it is set or its seconds are over, no recogniser gets more. The worker reads the clock itself: a busy
    event loop runs its own timer late. It is asked again before every piece of a body, because connecting can
    outlast the wait. A piece that is already with the socket may still go out.
    """

    def __init__(self, seconds: float = math.inf):
        super().__init__()
        self._until = monotonic() + seconds
        self.ended_in_time = False

    def _over(self) -> bool:
        return self.is_set() or monotonic() >= self._until

    def __call__(self, _billable=None):
        if self._over():
            raise SourceUnavailable()
        self.ended_in_time = False  # Another recogniser is asked.

    def recognition_ended(self) -> None:
        """From its worker, before anything else it has to do: what it has now is not late."""
        if not self._over():
            self.ended_in_time = True


def _question() -> StopSending | None:
    check = _dispatch_check.get()
    return check if isinstance(check, StopSending) else None


def stop_if_nobody_waits():
    """For steps that send no sound (the speech check, downloads): end the work of a question that is over."""
    question = _question()
    if question is not None:
        question()


def recognition_ended():
    """Before the removals at a recogniser. They take as long as they did before questions had a limit."""
    question = _question()
    if question is not None:
        question.recognition_ended()


class AudioDispatch(httpx.Auth):
    """Authorize *inside* send, after the HTTP privacy permit and before transport.

    Provider credentials are already in the headers. A deadline expiring here
    cannot be an ambiguous paid submission.
    """

    def __init__(self, *, billable=True):
        self.check, self.billable = _dispatch_check.get(), billable
        self.started = False

    def options(self) -> dict[str, Any]:
        return {'auth': self} if self.check is not None else {}

    def _authorize(self):
        if self.check is not None:
            self.check(self.billable)
        self.started = True

    def _unbilled(self):
        unbilled = getattr(self.check, 'unbilled', None)
        if unbilled is not None and self.started:
            unbilled()

    def _answered(self, response):
        """A refusal over the key, credits or rate: the vendor processed nothing and charges nothing."""
        if response.status_code in UNBILLED_STATUSES:
            self._unbilled()

    def sync_auth_flow(self, request):
        self._authorize()
        if isinstance(self.check, StopSending):
            request.stream = _CheckedBody(self, request.stream)
        self._answered((yield request))

    async def async_auth_flow(self, request):
        from utils.executors import db_executor, run_blocking

        await run_blocking(db_executor, self._authorize)
        self._answered((yield request))

    def refused(self, error):
        """Whether the check stopped the request that raised ``error``."""
        if isinstance(error, NEVER_CONNECTED):
            self._unbilled()
        return self.check is not None and not self.started


class _CheckedBody(httpx.SyncByteStream):
    def __init__(self, dispatch, body):
        self.dispatch, self.body = dispatch, body

    def __iter__(self):
        self.dispatch.started = False  # Stopped before the first piece, the vendor has nothing to bill.
        for part in self.body:
            for start in range(0, len(part), PIECE_BYTES):  # A multipart field can hold the whole clip.
                self.dispatch.check()
                self.dispatch.started = True
                yield part[start : start + PIECE_BYTES]


def own_client_options() -> dict[str, Any]:
    """For Omi's own recognisers, which no admission covers: only ``StopSending`` holds their requests back."""
    dispatch = AudioDispatch(billable=False)
    return dispatch.options() if isinstance(dispatch.check, StopSending) else {}


def before_post(service, seconds, post_number=1):
    """All clients call this inside their retry loop, immediately before a billable POST."""
    if not epoch():
        return
    try:
        _consume(service, seconds, post_number)
    except Exception as error:
        raise AdmissionRefused('vendor admission unavailable') from error


def _consume(service, seconds, post_number):
    from utils.batch_pipeline.route_selection import serving_health
    from utils.batch_pipeline.vendor_health import RedisStore, VendorHealthService

    health = serving_health()
    if not isinstance(health, VendorHealthService) or not isinstance(health.shared, RedisStore):
        raise RuntimeError('shared vendor admission unavailable')
    if not math.isfinite(seconds) or seconds <= 0 or not health.enabled():
        raise RuntimeError('missing vendor admission evidence')
    token = _attempt.get()
    if token is None or post_number > 1:
        # Only an explicit unbilled refusal can reach a later create attempt.
        token = uuid4().hex if token is None else f'{token}:{post_number}'
        if not health.allows(service)[0] or not health.reserve(service, seconds, token=token)[0]:
            raise RuntimeError('vendor admission refused')
    if not health.shared.client.eval(_CONSUME, 2, policy_key(service), ticket_key(service, token), epoch(), seconds):
        raise RuntimeError('vendor ticket unavailable')


async def before_post_async(service, seconds, post_number=1):
    if epoch():
        from utils.executors import db_executor, run_blocking

        await run_blocking(db_executor, before_post, service, seconds, post_number)


def feedback(client, service, *, funds=False, pushback=False):
    """Latch credit refusal until explicit funds verification. Halve once per minute."""
    key = policy_key(service)
    if funds:
        client.set(key + ':funds', 1)
    elif pushback:
        client.eval(
            """
            local minute = math.floor(redis.call('TIME')[1]/60)
            if redis.call('HGET', KEYS[1], 'epoch') == ARGV[1]
                and tonumber(redis.call('HGET', KEYS[1], 'last_cut') or '') ~= minute then
                local slots = tonumber(redis.call('HGET', KEYS[1], 'slots'))
                redis.call('HSET', KEYS[1], 'slots', math.floor(slots/2), 'direction', 0, 'last_cut', minute)
            end
        """,
            1,
            key,
            epoch(),
        )


def publish(
    client,
    service,
    *,
    sampled_at,
    capture_rate,
    capture_hours,
    micros_per_capture_hour,
    micros_per_hour,
    per_unit,
    floor,
    quota,
    spend_slots,
    reserve_finish,
    stopped,
):
    """One controller tick from an aggregate snapshot. A stale writer cannot undo a cut.

    The caller supplies reconciled, upper-bound invoice rates and the per-vendor
    allocation in slots. Both vendors still debit the same hard rolling budget.
    """
    key = policy_key(service)
    if not epoch() or any(
        not math.isfinite(x) or x < 0
        for x in (
            capture_rate,
            capture_hours,
            per_unit,
            floor,
            quota,
            spend_slots,
            micros_per_capture_hour,
            micros_per_hour,
        )
    ):
        raise ValueError('invalid vendor inputs')
    if not all(type(x) is int for x in (floor, quota, spend_slots, micros_per_hour, micros_per_capture_hour)):
        raise ValueError('expected integer limits')
    budget = min(DAY_MICROS, math.floor(capture_hours * micros_per_capture_hour))
    target, ceiling = target_slots(service, capture_rate, per_unit, floor, quota, spend_slots)
    bound = 'rollout' if ceiling == MAXIMUM[service] else 'spend' if ceiling == spend_slots else 'quota'
    with client.pipeline() as pipe:
        pipe.watch(key, key + ':funds')
        now = int(pipe.time()[0])
        previous = {k.decode() if isinstance(k, bytes) else k: v for k, v in pipe.hgetall(key).items()}
        if not 0 <= now - sampled_at < 90 or int(previous.get('sample', 0)) // 60 >= sampled_at // 60:
            return False
        current = Controller()
        if previous.get('epoch') in (epoch(), epoch().encode()) and int(previous['until']) > now:
            current = Controller(int(previous['slots']), int(previous['direction']))
        state = current.tick(
            target, ceiling, stopped=stopped or pipe.exists(key + ':funds') or not budget or not micros_per_hour
        )
        pipe.multi()
        pipe.hset(
            key,
            mapping={
                'epoch': epoch(),
                'capture': capture_rate,
                'target': target,
                'ceiling': ceiling,
                'bound': bound,
                'until': int(sampled_at + 120),
                'sample': int(sampled_at),
                'slots': state.slots,
                'direction': state.direction,
                'finish': int(service == 'soniox' and reserve_finish),
                'micros_per_hour': micros_per_hour,
                'daily_micros': budget,
            },
        )
        pipe.execute()
    return True


def export(client, service, now):
    key = policy_key(service)
    fields = client.hmget(key, 'epoch', 'until', 'capture', 'slots', 'ceiling', 'bound')
    version, expiry, capture, slots, ceiling, bound = fields
    if version not in (epoch(), epoch().encode()) or int(expiry) <= now or client.exists(key + ':funds'):
        CAP.labels(service).set(0)
        return
    CAP.labels(service).set(int(slots))
    DEMAND.set(float(capture))
    for name in ('rollout', 'spend', 'quota'):
        CEILING.labels(service, name).set(int(ceiling) if bound in (name, name.encode()) else 0)
