"""Uncached, fail-closed hourly provider backlog budget; called inside merge's transaction."""

import logging
import math
import random
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from threading import Lock
from typing import TypeGuard, cast

from cachetools import TTLCache, cached
from google.api_core.exceptions import Aborted
from prometheus_client import Counter, Gauge

from config import historical_tier
from config.batch_pipeline import Priority, provider_backlog_release_closed
from config.batch_pipeline_backlog_release import MIN_REACH_SECONDS, pause_on_fresh, valid_owner_keys
from config.plan_catalog import PAID_PLAN_TYPES
from config.subscription_promo import PROMO_FIELD, effective_promo_subscription_payload
from database._client import get_data_plane_firestore_client
from models.users import Subscription
from utils.batch_pipeline import free_ready
from utils.marketplace_reviewers import is_marketplace_reviewer
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
COMMITTED = Counter('omi_batch_pipeline_backlog_committed_total', 'Observed metered backlog commits')
REFUSED = Counter('omi_batch_pipeline_backlog_refused_total', 'Backlog gate refusals', ['reason'])


FIELDS = ('state', 'rate_per_hour', 'reach_seconds', 'window', 'tokens_used', 'updated_at')
POLICY_FIELDS = ('schema_version', 'mode', 'owner_keys')
HEARTBEAT_AGE = Gauge('omi_batch_pipeline_backlog_heartbeat_age_seconds', 'Age at last gate observation')
TOKENS_GRANTED = Counter('omi_batch_pipeline_backlog_tokens_granted_total', 'Observed durable token grants')
ALLOWLIST_HITS = Counter('omi_batch_pipeline_backlog_allowlist_hits_total', 'Observed commits for allowlisted owners')
FREE_COMMITTED = Counter('omi_batch_pipeline_free_ready_committed_total', 'Observed commits for free owners')
TOKENS_USED = Gauge('omi_batch_pipeline_backlog_window_tokens_used', 'Durable usage at last heartbeat')
WINDOW = Gauge('omi_batch_pipeline_backlog_token_window', 'Epoch hour of observed durable usage')
# Refills debit the same gate that old binaries charge per release. Between
# refills a worker only spends previously debited credit on one small document.
BLOCK = 16
TOKEN_KEYS = tuple(f'prepaid-{index:02d}' for index in range(16))
HEARTBEAT_SECONDS = 180  # A gate document older than this has no live writer.
# Shortest and longest poll interval of a transcribed upload that waits for the release. Behind a closed release it
# changes only when an operator opens it; an open one takes days to reach every upload. Phones obey any hint and
# forget it at a restart; they already ask only every six hours about an upload held on the server.
HELD_POLL_MS = {
    'closed': (4 * 60 * 60 * 1000, 6 * 60 * 60 * 1000),
    'open': (60 * 60 * 1000, 120 * 60 * 1000),
}
OBSERVED_SECONDS = 60
OBSERVE_TIMEOUT_SECONDS = 2
_observed: dict[str, tuple[float, str | None]] = {}  # Namespace -> (monotonic read time, gate state).
TOKENS_PER_DOCUMENT_MIN = 60  # One release a minute does not contend, so a small rate keeps one exact count.
PLAN_TTL_SECONDS = 300  # One users/{uid} read per owner per process in this window; a downgrade holds after it.


@cached(TTLCache(maxsize=10_000, ttl=PLAN_TTL_SECONDS), lock=Lock())
def paid_owner(owner_id: str) -> bool:
    """Only a paid plan releases; free, trial, unknown or a failed lookup stays held."""
    try:
        if not owner_id or owner_id == 'omi-release-probe' or is_marketplace_reviewer(owner_id):
            return False
        # CPU intake's upload_entitlement imports account deletion and Cloud Tasks. The GPU
        # committer only needs the stored subscription and its promotional floor, never provisioning.
        user = get_data_plane_firestore_client().collection('users').document(owner_id)
        fields = user.get(field_paths=['subscription', PROMO_FIELD]).to_dict() or {}
        stored = fields.get('subscription', {})
        if stored.get('status') == 'trialing':
            return False
        if stored.get('plan') == 'free':
            stored = {**stored, 'plan': 'basic'}
        subscription = Subscription.model_validate(stored)
        now = datetime.now(timezone.utc)
        if subscription.trial_end and subscription.trial_end > now.timestamp():
            return False
        effective = effective_promo_subscription_payload(subscription.model_dump(), fields.get(PROMO_FIELD), now=now)
        # A cancellation retains paid access through the end of the purchased period.
        return effective['plan'] in PAID_PLAN_TYPES and (effective.get('current_period_end') or 0) >= now.timestamp()
    except Exception as error:
        logger.warning('event=batch_merge outcome=backlog_plan_unavailable exception_type=%s', type(error).__name__)
        return False


def _number(value: object) -> TypeGuard[float]:
    return type(value) in (int, float) and math.isfinite(cast(float, value))


@dataclass(frozen=True)
class Gate:
    state: str
    rate_per_hour: int
    reach_seconds: int  # 0 means no reach limit.
    window: int
    tokens_used: int
    updated_at: float
    schema_version: int = 1
    mode: str = 'all'
    owner_keys: tuple[str, ...] = ()
    free: bool = False  # This piece passes as a free owner's (``free_ready``), not as a paid one's.

    @classmethod
    def parse(cls, row: dict) -> 'Gate | None':
        """Every field is required and nothing else is allowed: a partial document must not reset the budget."""
        versioned = set(row) == set(FIELDS + POLICY_FIELDS)
        if set(row) != set(FIELDS) and not versioned:
            return None
        if versioned and (
            type(row['schema_version']) is not int
            or row['schema_version'] != 2
            or row['mode'] not in ('all', 'allowlist_only')
            or not valid_owner_keys(row['owner_keys'])
        ):
            return None
        gate = cls(
            state=row['state'],
            rate_per_hour=row['rate_per_hour'],
            reach_seconds=row['reach_seconds'],
            window=row['window'],
            tokens_used=row['tokens_used'],
            updated_at=row['updated_at'],
            schema_version=2 if versioned else 1,
            mode=row['mode'] if versioned else 'all',
            owner_keys=tuple(row['owner_keys']) if versioned else (),
        )
        counts = (gate.rate_per_hour, gate.reach_seconds, gate.window, gate.tokens_used)
        if any(type(value) is not int or value < 0 for value in counts):
            return None
        if gate.state not in ('open', 'closed') or not _number(gate.updated_at) or gate.updated_at < 0:
            return None
        if gate.window > gate.hour():  # Tokens counted against an hour the heartbeat has not reached.
            return None
        if versioned and gate.reach_seconds and gate.reach_seconds < MIN_REACH_SECONDS:
            return None
        return gate

    def debited(self, count: int) -> dict:
        """Preserve the legacy gate schema, policy and heartbeat clock on refill."""
        row = {name: getattr(self, name) for name in FIELDS}
        if self.schema_version == 2:
            row.update(schema_version=2, mode=self.mode, owner_keys=list(self.owner_keys))
        return {**row, 'window': self.hour(), 'tokens_used': self.used() + count}

    def refusal(self, job: dict, now: float) -> str | None:
        if self.state != 'open':
            return 'closed'
        if not 0 <= now - self.updated_at < HEARTBEAT_SECONDS:
            return 'stale'
        if self.mode == 'allowlist_only' and job.get('owner_key') not in self.owner_keys:
            return 'allowlist'
        capture, duration = job.get('capture_at'), job.get('duration_seconds')
        if not (_number(capture) and _number(duration) and duration >= 0):
            return 'job'
        if self.reach_seconds and now - capture - duration > self.reach_seconds:
            return 'reach'
        if self.used() > self.rate_per_hour or not self.rate_per_hour:
            return 'rate'
        return None

    def hour(self) -> int:
        """The heartbeat is the one clock for the budget hour, so a committer's fast or slow clock cannot roll it."""
        return int(self.updated_at // 3600)

    def used(self) -> int:
        return self.tokens_used if self.window == self.hour() else 0


def read(
    tx, job: dict, now: Callable[[], float], source: str, *, store, owner: dict | None = None
) -> tuple[Gate | None, str | None]:
    """Return the open gate, or a bounded refusal. Never refresh the operator heartbeat.

    ``owner`` is the caller's owner row: a free owner's grant (``free_ready``) is left on it.
    """
    if provider_backlog_release_closed():
        return None, 'closed'
    try:
        row = tx.get('backlog_release', 'gate')
    except Aborted:
        raise
    except Exception as error:
        logger.warning(
            'event=batch_merge outcome=backlog_gate_unavailable source=%s exception_type=%s count=1',
            source,
            type(error).__name__,
        )
        record_fallback(
            component='firestore_read',
            from_mode='backlog_gate',
            to_mode='backlog_hold',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None, 'error'
    if not row:
        return None, 'missing'
    gate = Gate.parse(row)
    if gate is None:
        return None, 'closed'
    observed_at = now()
    HEARTBEAT_AGE.set(max(0, observed_at - gate.updated_at))
    reason = gate.refusal(job, observed_at)
    if reason:
        return None, reason
    if pause_on_fresh():
        # Never cache a quiet sample across commits or transaction retries.
        # Check even when the debit comes from a prepaid token document.
        try:
            waiting = store.ready_for_capacity(int(Priority.FRESH), observed_at, cap=1)
        except Aborted:
            raise
        except Exception as error:
            logger.warning('event=batch_merge outcome=fresh_count_unavailable exception_type=%s', type(error).__name__)
            return None, 'error'
        if type(waiting) is not int or waiting < 0:
            return None, 'error'
        if waiting:
            return None, 'fresh'
        reason = gate.refusal(job, now())
        if reason:
            return None, reason
    if not _transcript_only(job, observed_at):
        return None, 'recent'  # A release does no model work, so this waits until the age rule covers it.
    if not paid_owner(job.get('owner_id', '')):
        try:
            reason = 'unpaid' if owner is None else free_ready.refusal(tx, owner, job, observed_at, store)
        except Aborted:
            raise
        except Exception as error:
            logger.warning('event=free_ready outcome=unavailable exception_type=%s', type(error).__name__)
            return None, 'error'
        return (None, reason) if reason else (replace(gate, free=True), None)
    return gate, None


def observed_state(store) -> str | None:
    """``open`` or ``closed`` right now, for a poll hint only: never authority to hold or commit a row.

    The services that answer polls do not carry the release configuration, so this reads the document the
    heartbeat refreshes. One read serves a process for a minute, and it is a snapshot outside the poll's
    transaction because a lock there would contend with the heartbeat and every token refill. A gate that is
    stale, missing or unreadable answers None, which keeps the ordinary poll interval.
    """
    checked = _observed.get(store.namespace)
    if checked is not None and 0 <= time.monotonic() - checked[0] < OBSERVED_SECONDS:
        return checked[1]
    try:
        row = store.run_read_only(
            lambda tx: tx.get('backlog_release', 'gate'), deadline=time.monotonic() + OBSERVE_TIMEOUT_SECONDS
        )
        gate = Gate.parse(row) if row else None
        state = gate.state if gate and 0 <= time.time() - gate.updated_at < HEARTBEAT_SECONDS else None
    except Exception:
        record_fallback(
            component='firestore_read',
            from_mode='backlog_gate',
            to_mode='default_poll_interval',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        state = None
    _observed[store.namespace] = (time.monotonic(), state)
    return state


def held_poll_ms(state: str, job_id: str) -> int:
    """Fixed per upload within the state's range, so neither phones nor one phone's uploads come back together."""
    shortest, longest = HELD_POLL_MS[state]
    return shortest + zlib.crc32(job_id.encode()) % (longest - shortest)


def spend(tx, gate: Gate, pick: Callable[[int], int] = random.randrange) -> str | None:
    """Spend after the last other read, in the transaction that read the live gate and commits the result.

    Reserve at most one block per refill, including this release. Old writers
    see the entire debit, even on rollback. No heartbeat or worker refunds it.
    """
    hour, rate, used = gate.hour(), gate.rate_per_hour, gate.used()
    if gate.state != 'open' or used > rate:
        return 'closed'
    if rate < 2 * TOKENS_PER_DOCUMENT_MIN:
        # Keep small pilots exact without an extra read or any stranded capacity.
        if used >= rate:
            return 'rate'
        tx.put('backlog_release', 'gate', gate.debited(1))
        return None

    key = TOKEN_KEYS[pick(min(len(TOKEN_KEYS), rate // TOKENS_PER_DOCUMENT_MIN))]
    try:
        row = tx.get_existing('backlog_release', key)
    except Aborted:
        raise
    except Exception:
        record_fallback(
            component='firestore_read',
            from_mode='backlog_credit',
            to_mode='backlog_hold',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return 'error'
    if row is not None:
        if (
            set(row) != {'window', 'rate', 'debited_through', 'remaining'}
            or any(type(value) is not int or value < 0 for value in row.values())
            or row['window'] > hour
            or row['remaining'] >= BLOCK
            or not row['remaining'] < row['debited_through'] <= row['rate']
        ):
            return 'closed'
        if row['window'] == hour:
            if row['debited_through'] > used:
                return 'closed'
            if row['rate'] == rate and row['remaining']:
                tx.put('backlog_release', key, {**row, 'remaining': row['remaining'] - 1})
                return None

    if used >= rate:
        return 'rate'
    debit = min(BLOCK, rate - used)
    tx.put('backlog_release', 'gate', gate.debited(debit))
    tx.put(
        'backlog_release',
        key,
        {
            'window': hour,
            'rate': rate,
            'debited_through': used + debit,
            'remaining': debit - 1,
        },
    )
    return None


def _transcript_only(job: dict, now: float) -> bool:
    """An untrusted clock proves no age, so it needs an explicit non-fresh admission stamp."""
    if job.get('capture_time_trust') == historical_tier.UNTRUSTED:
        return job.get('fresh_capture') is False
    return historical_tier.applies(job.get('capture_at'), None, now)


def mark(entry: dict, owner: dict, job: dict, gate: Gate | None, now: float) -> None:
    """Stamp speech the closed gate held, which gets a transcript and no model work.

    Everything the gate releases is marked: ``read`` refused the rest. Of the pieces that commit without a
    token behind a released head, only those queued before the owner's release first started are, and a
    recent one keeps its summary.
    """
    if gate is not None:
        owner.setdefault('backlog_release_started_at', now)
        entry['backlog_release'] = True
        return
    if job.get('idle_backlog'):  # Parked by the allowance, not by this gate.
        return
    if job.get('enqueued_at', 0) >= owner.get('backlog_release_started_at', 0):
        return
    if _transcript_only(job, now):
        entry['backlog_release'] = True


def projection_refusal(tx, owner: dict, depth: int, *, owner_key: str, owner_id: str) -> str | None:
    """Reuse the owner log/projection watermark, but uncertainty cannot grant backlog headroom."""
    from config.batch_pipeline import MERGE_CATCH_UP_DEPTH_DEFAULT

    sequence = owner.get('log_sequence', 0)
    if type(sequence) is not int or sequence < 0:
        return 'projection'
    projected = owner.get('projection_watermark')
    done = 0
    if projected is not None:
        if not isinstance(projected, str) or not projected:
            return 'projection'
        result = tx.get('results', projected)
        done = result.get('log_sequence')
        if (
            result.get('owner_key') != owner_key
            or result.get('owner_id') != owner_id
            or result.get('segment_id') != projected
            or type(done) is not int
            or not 1 <= done <= sequence
            or not isinstance(owner.get('log_tail'), str)
            or not owner['log_tail']
            or ((done == sequence) != (owner['log_tail'] == projected))
        ):
            return 'projection'
    # Turning off fresh-first depth must never turn off the backlog flood guard.
    return 'projection' if sequence - done >= (depth or MERGE_CATCH_UP_DEPTH_DEFAULT) else None
