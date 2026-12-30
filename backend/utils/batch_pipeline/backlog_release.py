"""Uncached, fail-closed hourly provider backlog budget; called inside merge's transaction."""

import logging
import math
import random
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import partial
from threading import Lock
from typing import TypeGuard, cast

from cachetools import TTLCache, cached
from google.api_core.exceptions import Aborted
from prometheus_client import Counter, Gauge

from config.batch_pipeline import Priority, provider_backlog_release_closed
from config.batch_pipeline_backlog_release import MIN_REACH_SECONDS, pause_on_fresh, valid_owner_keys
from config.plan_catalog import PAID_PLAN_TYPES
from config.subscription_promo import PROMO_FIELD, effective_promo_subscription_payload
from database._client import get_data_plane_firestore_client
from database.backlog_release_reads import READ_TIMEOUT_SECONDS
from models.users import Subscription
from utils.marketplace_reviewers import is_marketplace_reviewer
from utils.batch_pipeline import backlog_release_checks as checks, free_ready
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)
COMMITTED = Counter('omi_batch_pipeline_backlog_committed_total', 'Observed metered backlog commits')
REFUSED = Counter('omi_batch_pipeline_backlog_refused_total', 'Backlog gate refusals', ['reason'])


FIELDS = ('state', 'rate_per_hour', 'reach_seconds', 'window', 'tokens_used', 'updated_at')
POLICY_FIELDS = ('schema_version', 'mode', 'owner_keys')
# An open gate has its own version. A committer from before the per-piece checks knows only version 2 and reads
# this one as invalid, which it treats as closed: a rollback or a late old revision releases nothing. The other way
# round, an open gate an older heartbeat wrote stays readable, so its count carries over, but releases nothing.
CLOSED_VERSION, OPEN_VERSION = 2, 3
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
HINT_SECONDS = 60
# Namespace -> (monotonic read time, why nobody releases, who is on the list).
_hints: dict[str, tuple[float, str | None, tuple[str, ...]]] = {}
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
        # Inside the merge transaction: one bounded attempt.
        row = user.get(field_paths=['subscription', PROMO_FIELD], timeout=READ_TIMEOUT_SECONDS, retry=None)
        fields = row.to_dict() or {}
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
    free: bool = False  # Read for a free owner: ``free_ready`` judges the pieces too.

    @classmethod
    def parse(cls, row: dict) -> 'Gate | None':
        """Every field is required and nothing else is allowed: a partial document must not reset the budget."""
        versioned = set(row) == set(FIELDS + POLICY_FIELDS)
        if set(row) != set(FIELDS) and not versioned:
            return None
        if versioned and (
            type(row['schema_version']) is not int
            or row['schema_version'] not in (CLOSED_VERSION, OPEN_VERSION)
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
            schema_version=row['schema_version'] if versioned else 1,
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
        if self.schema_version != 1:
            row.update(schema_version=self.schema_version, mode=self.mode, owner_keys=list(self.owner_keys))
        return {**row, 'window': self.hour(), 'tokens_used': self.used() + count}

    def standing(self, now: float) -> str | None:
        """Why nobody may release now."""
        if not self.opened():
            return 'closed'
        if not 0 <= now - self.updated_at < HEARTBEAT_SECONDS:
            return 'stale'
        # Only named accounts are ever released. Every other mode releases nothing.
        return None if self.mode == 'allowlist_only' else 'allowlist'

    def refusal(self, owner_key: str, now: float) -> str | None:
        """Why this account may not release now. What belongs to one piece is judged by the checks, not here."""
        if reason := self.standing(now):
            return reason
        if owner_key not in self.owner_keys:
            return 'allowlist'
        used = self.used()
        # A small rate keeps one exact count, so a spent hour is refused before any check is read. At a larger
        # one, tokens paid for in advance may be left.
        if used > self.rate_per_hour or (used >= self.rate_per_hour and self.exact()):
            return 'rate'
        return None

    def opened(self) -> bool:
        return self.state == 'open' and self.schema_version == OPEN_VERSION

    def exact(self) -> bool:
        return self.rate_per_hour < 2 * TOKENS_PER_DOCUMENT_MIN

    def beyond_reach(self, job: dict, now: float) -> bool:
        return bool(self.reach_seconds) and now - job['capture_at'] - job['duration_seconds'] > self.reach_seconds

    def hour(self) -> int:
        """The heartbeat is the one clock for the budget hour, so a committer's fast or slow clock cannot roll it."""
        return int(self.updated_at // 3600)

    def used(self) -> int:
        return self.tokens_used if self.window == self.hour() else 0


def read(
    tx, owner_key: str, owner_id: str, now: Callable[[], float], source: str, *, store
) -> tuple[Gate | None, str | None]:
    """Return the open gate, or a bounded refusal. Never refresh the operator heartbeat."""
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
    reason = gate.refusal(owner_key, observed_at)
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
        reason = gate.refusal(owner_key, now())
        if reason:
            return None, reason
    if paid_owner(owner_id):
        return gate, None
    return (replace(gate, free=True), None) if free_ready.in_cohort(owner_id) else (None, 'unpaid')


def hint(store, owner_key: str, now: float) -> str | None:
    """Why a release transaction for this account is not worth opening now, or None. Never authority to commit.

    Most accounts with held speech are not on the list. One shared read a minute answers for all of them; the
    transaction reads the live gate again. A failed read counts as a refusal for that minute: a listed account
    waits, and nobody else's commit pays for another read or transaction.
    """
    read_only = getattr(store, 'run_read_only', None)
    if read_only is None:
        return None  # A store without such a read: the transaction decides.
    checked = _hints.get(store.namespace)
    if checked is None or not 0 <= time.monotonic() - checked[0] < HINT_SECONDS:
        refusal, listed = 'error', ()
        try:
            row = read_only(
                lambda tx: tx.get('backlog_release', 'gate'), deadline=time.monotonic() + OBSERVE_TIMEOUT_SECONDS
            )
            gate = Gate.parse(row) if row else None
            refusal = 'missing' if not row else 'closed' if gate is None else gate.standing(now)
            listed = gate.owner_keys if gate else ()
        except Exception as error:
            logger.warning('event=batch_merge outcome=backlog_hint_unavailable exception_type=%s', type(error).__name__)
        checked = _hints[store.namespace] = (time.monotonic(), refusal, listed)
    return checked[1] or (None if owner_key in checked[2] else 'allowlist')


def observed_state(store) -> str | None:
    """``open`` or ``closed`` right now, for a poll hint only: never authority to hold or commit a row.

    The services that answer polls do not carry the release configuration, so this reads the document the
    heartbeat refreshes. One read serves a process for a minute, and it is a snapshot outside the poll's
    transaction because a lock there would contend with the heartbeat and every token refill. A stale gate
    releases nothing, whatever it says, so it answers ``closed``. A gate that is missing or unreadable answers
    None, which keeps the ordinary poll interval.
    """
    checked = _observed.get(store.namespace)
    if checked is not None and 0 <= time.monotonic() - checked[0] < OBSERVED_SECONDS:
        return checked[1]
    try:
        row = store.run_read_only(
            lambda tx: tx.get('backlog_release', 'gate'), deadline=time.monotonic() + OBSERVE_TIMEOUT_SECONDS
        )
        gate = Gate.parse(row) if row else None
        state = gate.state if gate else None
        if gate and (gate.mode == 'allowlist_only' or not 0 <= time.time() - gate.updated_at < HEARTBEAT_SECONDS):
            state = 'closed'  # Open for a few named accounts, or no live writer: everyone else's uploads still wait.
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


def pick(
    tx, gate: Gate, owner: dict, key: str, owner_id: str, now: Callable[[], float], facts, *, placement, store
) -> tuple[dict | None, str | None]:
    """The piece this commit releases. An unreadable check refuses, and passes nothing over."""
    try:
        judge = partial(free_ready.judge, store=store) if gate.free else None
        job, reason = checks.next_piece(
            tx, owner, key, owner_id, now(), facts, placement=placement, beyond_reach=gate.beyond_reach, judge=judge
        )
    except Aborted:
        raise
    except Exception as error:
        logger.warning('event=batch_merge outcome=backlog_check_unavailable exception_type=%s', type(error).__name__)
        record_fallback(
            component='firestore_read',
            from_mode='backlog_checks',
            to_mode='backlog_hold',
            reason='unavailable',
            outcome='degraded',
            log=logger,
        )
        return None, 'unavailable'
    # The checks take time: judge the gate and the picked piece by the live clock.
    if job is not None:
        reason = gate.refusal(key, now()) or ('reach' if gate.beyond_reach(job, now()) else None)
        if reason:
            return None, reason
    return job, reason


def spend(tx, gate: Gate, pick: Callable[[int], int] = random.randrange) -> str | None:
    """Spend after the last other read, in the transaction that read the live gate and commits the result.

    Reserve at most one block per refill, including this release. Old writers
    see the entire debit, even on rollback. No heartbeat or worker refunds it.
    """
    hour, rate, used = gate.hour(), gate.rate_per_hour, gate.used()
    if not gate.opened() or used > rate:
        return 'closed'
    if gate.exact():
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
    # Turning off fresh-first depth must never turn off the backlog flood guard. Every released piece that is
    # not yet in a conversation must also still be among the spans the checks compare with.
    limit = min(depth or MERGE_CATCH_UP_DEPTH_DEFAULT, checks.SPANS_KEPT)
    return 'projection' if sequence - done >= limit else None
